#!/usr/bin/env python3

import json
import logging
import re
import html
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.enum.shapes import MSO_SHAPE
import webcolors
from PIL import Image
import io
import requests

logger = logging.getLogger(__name__)

DEFAULT_BACKGROUND_COLOR = (59, 130, 246)
DEFAULT_TEXT_COLOR = (255, 255, 255)
BRIGHTNESS_THRESHOLD = 100

SLIDE_WIDTH_INCHES = 10
SLIDE_HEIGHT_INCHES = 7.5

TEXTBOX_LEFT_MARGIN = Inches(1.5)
TEXTBOX_WIDTH = Inches(7)
TEXTBOX_HEIGHT = Inches(1)

TEXT_WIDGET_SPACING = 1.2
IMAGE_WIDGET_SPACING = 2.0
SHAPE_WIDGET_SPACING = 1.5
MIN_START_Y_POSITION = 1.5

DEFAULT_FONT_SIZE = Pt(16)

PIXEL_TO_INCH_CONVERSION = 100
MAX_IMAGE_WIDTH_INCHES = Inches(8)
MAX_IMAGE_HEIGHT_INCHES = Inches(6)
IMAGE_REQUEST_TIMEOUT = 10

MIN_SHAPE_WIDTH = Inches(1.0)
MIN_SHAPE_HEIGHT = Inches(0.5)

BLANK_SLIDE_LAYOUT_INDEX = 6

class JsonToPowerPointConverter:
    def __init__(self):
        self.presentation = Presentation()

    def hex_to_rgb(self, hex_color):
        if hex_color == -1:
            return None
        
        if isinstance(hex_color, str):
            try:
                if hex_color.startswith('#'):
                    hex_color = hex_color[1:]
                return webcolors.hex_to_rgb(f"#{hex_color}")
            except:
                return None
        
        hex_color = hex_color & 0xFFFFFF
        return (
            (hex_color >> 16) & 0xFF,
            (hex_color >> 8) & 0xFF,
            hex_color & 0xFF
        )

    def clean_html_text(self, html_text):
        if not html_text:
            return ""
        
        try:
            text = re.sub(r'<[^>]+>', '', html_text)
            text = html.unescape(text)
            text = re.sub(r'\s+', ' ', text).strip()
            return text
        except Exception as e:
            logger.error(f"Error cleaning HTML text: {e}")
            return html_text

    def parse_style(self, style_str):
        try:
            return json.loads(style_str)
        except (json.JSONDecodeError, TypeError):
            return {}

    def get_frame_widgets(self, widgets):
        frames = {}
        orphan_widgets = []

        for i, widget in enumerate(widgets):
            try:
                canvased_object_data = widget.get('canvasedObjectData', {})
                if not canvased_object_data:
                    continue
                    
                widget_type = canvased_object_data.get('type', '')
                widget_json_str = canvased_object_data.get('json', '{}')
                
                if widget_type == 'slidecontainer':
                    continue
                
                if not widget_json_str:
                    continue
                    
                widget_data = json.loads(widget_json_str)

                if widget_type == 'frame':
                    frame_id = widget['id']
                    frames[frame_id] = {
                        'frame_data': widget_data,
                        'children': []
                    }
                elif '_parent' in widget_data and widget_data['_parent'] and 'id' in widget_data['_parent']:
                    parent_id = widget_data['_parent']['id']
                    if parent_id not in frames:
                        frames[parent_id] = {'frame_data': {}, 'children': []}
                    frames[parent_id]['children'].append(widget)
                else:
                    orphan_widgets.append(widget)

            except Exception as e:
                logger.error(f"Error processing widget {i}: {e}")
                continue
        return frames, orphan_widgets

    def set_slide_background(self, slide, color_rgb=DEFAULT_BACKGROUND_COLOR):
        try:
            background = slide.background
            fill = background.fill
            fill.solid()
            fill.fore_color.rgb = RGBColor(*color_rgb)
        except Exception as e:
            logger.error(f"Error setting slide background: {e}")

    def add_widgets_to_slide(self, slide, widgets):
        text_widgets = [w for w in widgets if w.get('canvasedObjectData', {}).get('type') == 'text']
        image_widgets = [w for w in widgets if w.get('canvasedObjectData', {}).get('type') == 'image']
        shape_widgets = [w for w in widgets if w.get('canvasedObjectData', {}).get('type') == 'shape']
        
        total_height = len(text_widgets) * TEXT_WIDGET_SPACING + len(image_widgets) * IMAGE_WIDGET_SPACING + len(shape_widgets) * SHAPE_WIDGET_SPACING
        start_y = max(MIN_START_Y_POSITION, (SLIDE_HEIGHT_INCHES - total_height) / 2)
        
        y_offset = start_y
        
        for widget in widgets:
            widget_type = widget.get('canvasedObjectData', {}).get('type', '')
            
            if widget_type == 'text':
                self.add_text_widget(slide, widget, y_offset)
                y_offset += TEXT_WIDGET_SPACING
            elif widget_type == 'shape':
                self.add_shape_widget(slide, widget, y_offset)
                y_offset += SHAPE_WIDGET_SPACING
            elif widget_type == 'image':
                self.add_image_widget(slide, widget, y_offset)
                y_offset += IMAGE_WIDGET_SPACING

    def add_text_widget(self, slide, widget, y_offset):
        try:
            widget_data = json.loads(widget.get('canvasedObjectData', {}).get('json', '{}'))
            text_content = widget_data.get('text', '')
            clean_text = self.clean_html_text(text_content)

            if not clean_text.strip():
                return

            textbox = slide.shapes.add_textbox(
                TEXTBOX_LEFT_MARGIN, Inches(y_offset), TEXTBOX_WIDTH, TEXTBOX_HEIGHT
            )
            text_frame = textbox.text_frame
            text_frame.text = clean_text

            paragraph = text_frame.paragraphs[0]
            paragraph.alignment = PP_ALIGN.CENTER
            font = paragraph.font
            font.size = DEFAULT_FONT_SIZE
            font.color.rgb = RGBColor(*DEFAULT_TEXT_COLOR)
            
            style = self.parse_style(widget_data.get('style', '{}'))
            if 'tc' in style:
                color_rgb = self.hex_to_rgb(style['tc'])
                if color_rgb:
                    brightness = sum(color_rgb) / 3
                    if brightness > BRIGHTNESS_THRESHOLD:
                        font.color.rgb = RGBColor(*color_rgb)
            if 'b' in style and style['b'] == 1:
                font.bold = True

        except Exception as e:
            logger.error(f"Error adding text widget: {e}")

    def add_shape_widget(self, slide, widget, y_offset):
        try:
            widget_data = json.loads(widget.get('canvasedObjectData', {}).get('json', '{}'))
            size = widget_data.get('size', {'width': 100, 'height': 100})
            scale = widget_data.get('scale', {}).get('scale', 1.0)
            style = self.parse_style(widget_data.get('style', '{}'))
            
            width = Inches(max(MIN_SHAPE_WIDTH.inches, size['width'] * scale / PIXEL_TO_INCH_CONVERSION))
            height = Inches(max(MIN_SHAPE_HEIGHT.inches, size['height'] * scale / PIXEL_TO_INCH_CONVERSION))
            left = Inches((SLIDE_WIDTH_INCHES - width.inches) / 2)
            top = Inches(y_offset)
            
            shape_type = widget_data.get('shape', 'rectangle')
            if shape_type == 'ellipse' or shape_type == 'circle':
                shape = slide.shapes.add_shape(MSO_SHAPE.OVAL, left, top, width, height)
            else:
                shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)

            if 'bc' in style:
                bg_color = self.hex_to_rgb(style['bc'])
                if bg_color:
                    fill = shape.fill
                    fill.solid()
                    fill.fore_color.rgb = RGBColor(*bg_color)

        except Exception as e:
            logger.error(f"Error adding shape widget: {e}")

    def add_image_widget(self, slide, widget, y_offset):
        try:
            widget_data = json.loads(widget.get('canvasedObjectData', {}).get('json', '{}'))
            resource = widget_data.get('resource', {})
            image_name = resource.get('name', 'image')
            image_info = widget_data.get('image', {})
            external_link = image_info.get('externalLink', '')
            
            if not external_link:
                return
            
            logger.info(f"Downloading image from: {external_link}")
            
            try:
                response = requests.get(external_link, timeout=IMAGE_REQUEST_TIMEOUT)
                response.raise_for_status()
                
                image = Image.open(io.BytesIO(response.content))
                img_width, img_height = image.size
                
                scale = widget_data.get('scale', {}).get('scale', 1.0)
                scaled_width = img_width * scale
                scaled_height = img_height * scale
                
                width = Inches(scaled_width / PIXEL_TO_INCH_CONVERSION)
                height = Inches(scaled_height / PIXEL_TO_INCH_CONVERSION)
                
                max_width = MAX_IMAGE_WIDTH_INCHES
                max_height = MAX_IMAGE_HEIGHT_INCHES
                
                if width > max_width:
                    scale_factor = max_width / width
                    width = max_width
                    height = height * scale_factor
                
                if height > max_height:
                    scale_factor = max_height / height
                    height = max_height
                    width = width * scale_factor
                
                left = Inches((SLIDE_WIDTH_INCHES - width.inches) / 2)
                top = Inches(y_offset)
                
                slide.shapes.add_picture(io.BytesIO(response.content), left, top, width, height)
                logger.info(f"Successfully added image: {image_name} ({img_width}x{img_height})")
                
            except requests.RequestException as e:
                logger.error(f"Failed to download image from {external_link}: {e}")
            except Exception as e:
                logger.error(f"Error processing image {image_name}: {e}")
            
        except Exception as e:
            logger.error(f"Error adding image widget: {e}")

    def convert(self, json_data):
        logger.info("Starting PowerPoint conversion...")
        content = json_data.get('content')
        if content is None:
            logger.error("No 'content' key found in JSON data")
            return
            
        widgets = content.get('widgets', [])
        logger.info(f"Found {len(widgets)} widgets")

        if not widgets:
            logger.info("No widgets found in JSON data")
            return

        frames, orphan_widgets = self.get_frame_widgets(widgets)

        slide_count = 0
        
        for frame_id, frame_info in frames.items():
            children = frame_info['children']
            
            slide_layout = self.presentation.slide_layouts[BLANK_SLIDE_LAYOUT_INDEX]
            slide = self.presentation.slides.add_slide(slide_layout)
            slide_count += 1
            
            self.set_slide_background(slide)
            self.add_widgets_to_slide(slide, children)

        if orphan_widgets:
            slide_layout = self.presentation.slide_layouts[BLANK_SLIDE_LAYOUT_INDEX]
            slide = self.presentation.slides.add_slide(slide_layout)
            slide_count += 1
            
            self.set_slide_background(slide)
            self.add_widgets_to_slide(slide, orphan_widgets)
        
        logger.info(f"TOTAL SLIDES CREATED: {len(self.presentation.slides)}")
