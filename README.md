# JSON to PowerPoint Converter

A Node.js and Python service that converts JSON board data into PowerPoint (.pptx) presentations using Docker Compose.

## How it Works

- Client sends JSON to `POST /convert`.
- Server validates the payload, generates a `jobId`, persists initial status in Redis, and enqueues a job to RabbitMQ (`conversion_jobs`).
- Python worker(s) consume jobs from RabbitMQ, parse frames/text/images/shapes, and generate a PPTX into a shared volume mapped to `./server/output/`.
- Worker emits status updates to a RabbitMQ exchange; the server consumes these and updates Redis (`queued` → `processing` → `completed` or `failed`).
- Client polls `GET /status/:jobId` until completion and then reads the file from `./server/output/`.

### Why this design (scalability & reliability)

- Decoupled, asynchronous processing: API stays fast and resilient even for long conversions.
- Horizontal scaling: add more workers to increase throughput (`docker-compose up --scale worker=3 -d`).
- Reliability: RabbitMQ provides durable queues and acknowledgments; jobs survive restarts and can be retried.
- Isolation of concerns: Node.js handles HTTP and coordination; Python specializes in document generation.

## How to Install and Run

### Prerequisites

- Docker Engine 20.10+
- Docker Compose 2.0+

### Quick Start

```bash
# Clone the repository
git clone <repository-url>
cd json-to-pptx

# Start all services
docker-compose up --build -d

# Check if services are running
docker-compose ps
```

The system will be available at:

- **API Server**: http://localhost:3000
- **RabbitMQ Management**: http://localhost:15672 (admin/password)

### Stop Services

```bash
# Stop all services
docker-compose down

# Stop and remove volumes (WARNING: deletes all data)
docker-compose down -v
```

## How to Send a Request

### Using Postman

1. **Method**: POST
2. **URL**: `http://localhost:3000/convert`
3. **Headers**:
   - `Content-Type: application/json`
4. **Body**: Raw JSON (use the content from `sample-input.json`)

### API Response

```json
{
  "success": true,
  "jobId": "uuid-here",
  "status": "queued",
  "message": "Conversion job has been queued for processing",
  "statusUrl": "/status/uuid-here"
}
```

## Where to Find Generated PPTX Files

Generated PowerPoint files are stored locally in:

- **Local path**: `./server/output/`
- **File naming**: `output_{jobId}.pptx`

### Accessing Files

Once a job is completed (status: "completed"), you can find the generated PowerPoint file in the `./server/output/` directory on your local machine.

### Supported Widget Types

- **frame**: Converted to individual PowerPoint slides
- **text**: Rendered as text boxes with styling support (fonts, colors, bold)
- **image**: Downloads and renders images from external URLs
- **shape**: Renders rectangles and ellipses/circles with styling

## API Endpoints

- `POST /convert` - Queue a conversion job
- `GET /status/:jobId` - Check job status
- `GET /health` - Health check

## Troubleshooting

```bash
# View logs
docker-compose logs -f

# Check service health
curl http://localhost:3000/health

# Restart services
docker-compose restart
```
