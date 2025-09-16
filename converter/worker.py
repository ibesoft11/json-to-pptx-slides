#!/usr/bin/env python3

import json
import os
import logging
import pika
import time
from datetime import datetime
from converter import JsonToPowerPointConverter

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class ConversionWorker:
    def __init__(self, rabbitmq_url='amqp://localhost'):
        self.rabbitmq_url = rabbitmq_url
        self.connection = None
        self.channel = None

        self.conversion_queue = 'conversion_jobs'
        self.status_exchange = 'job_status_exchange'
        self.status_routing_key = 'status'

        self.connect()

    def connect(self):
        try:
            parameters = pika.URLParameters(self.rabbitmq_url)
            self.connection = pika.BlockingConnection(parameters)
            self.channel = self.connection.channel()

            self.channel.queue_declare(queue=self.conversion_queue, durable=True)
            self.channel.exchange_declare(
                exchange=self.status_exchange,
                exchange_type='direct',
                durable=True
            )

            self.channel.basic_qos(prefetch_count=1)
            logger.info(f"Connected to RabbitMQ at {self.rabbitmq_url}")

        except Exception as e:
            logger.error(f"Failed to connect to RabbitMQ: {e}")
            raise

    def publish_status(self, job_id, status, **extra_data):
        try:
            status_message = {
                'jobId': job_id,
                'status': status,
                'timestamp': datetime.now().isoformat(),
                **extra_data
            }

            self.channel.basic_publish(
                exchange=self.status_exchange,
                routing_key=self.status_routing_key,
                body=json.dumps(status_message),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    timestamp=int(time.time())
                )
            )

            logger.info(f"Published status '{status}' for job {job_id}")

        except Exception as e:
            logger.error(f"Failed to publish status for job {job_id}: {e}")

    def process_job(self, job_data):
        job_id = None
        try:
            job_id = job_data['jobId']
            json_data = job_data['jsonData']
            output_path = job_data['outputPath']

            logger.info(f"Processing job {job_id}")

            self.publish_status(job_id, 'processing', startedAt=datetime.now().isoformat())

            if not json_data.get('content', {}).get('widgets'):
                raise ValueError("Invalid JSON: missing content.widgets")

            converter = JsonToPowerPointConverter()
            converter.convert(json_data)

            output_dir = os.path.dirname(output_path)
            os.makedirs(output_dir, exist_ok=True)

            converter.presentation.save(output_path)

            if not os.path.exists(output_path):
                raise RuntimeError("Output file was not created successfully")

            file_size = os.path.getsize(output_path)
            logger.info(f"Conversion completed for job {job_id}. Output size: {file_size} bytes")

            self.publish_status(
                job_id,
                'completed',
                completedAt=datetime.now().isoformat(),
                fileSizeBytes=file_size,
                outputPath=output_path
            )

            return {
                'success': True,
                'outputPath': output_path,
                'fileSizeBytes': file_size,
                'message': 'Conversion completed successfully'
            }

        except Exception as e:
            logger.error(f"Job {job_id} failed: {str(e)}")

            if job_id:
                self.publish_status(
                    job_id,
                    'failed',
                    failedAt=datetime.now().isoformat(),
                    error=str(e)
                )

            raise

    def callback(self, ch, method, properties, body):
        job_data = None
        job_id = 'unknown'
        
        try:
            job_data = json.loads(body.decode('utf-8'))
            job_id = job_data.get('jobId', 'unknown')

            logger.info(f"Received job: {job_id}")
            
            if 'jsonData' not in job_data:
                raise KeyError(f"Missing 'jsonData' key in job message. Available keys: {list(job_data.keys())}")

            self.process_job(job_data)

            ch.basic_ack(delivery_tag=method.delivery_tag)
            logger.info(f"Job {job_id} completed and acknowledged")

        except Exception as e:
            logger.error(f"Error processing message: {e}")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

    def run(self):
        logger.info("Starting conversion worker...")

        try:
            self.channel.basic_consume(
                queue=self.conversion_queue,
                on_message_callback=self.callback
            )

            self.channel.start_consuming()

        except KeyboardInterrupt:
            self.channel.stop_consuming()
            self.connection.close()
            logger.info("Worker shutdown complete")

        except Exception as e:
            logger.error(f"Worker error: {e}")
            self.connection.close()
            raise

def main():
    rabbitmq_url = os.getenv('RABBITMQ_URL', 'amqp://localhost')
    worker = ConversionWorker(rabbitmq_url=rabbitmq_url)
    worker.run()

if __name__ == "__main__":
    main()