const express = require("express");
const cors = require("cors");
const path = require("path");
const fs = require("fs").promises;
const amqp = require("amqplib");
const redis = require("redis");
const { v4: uuidv4 } = require("uuid");

const app = express();
const PORT = process.env.PORT || 3000;
const RABBITMQ_URL = process.env.RABBITMQ_URL || "amqp://localhost";
const REDIS_URL = process.env.REDIS_URL || "redis://localhost:6379";

app.use(cors());
app.use(express.json({ limit: "50mb" }));

const OUTPUT_DIR = path.join(__dirname, "output");

const CONVERSION_QUEUE = "conversion_jobs";
const STATUS_QUEUE = "job_status";
const STATUS_EXCHANGE = "job_status_exchange";

let connection = null;
let channel = null;

const redisClient = redis.createClient({ url: REDIS_URL });
const JOB_STATUS_PREFIX = "job:status:";

async function ensureDirectories() {
  try {
    await fs.access(OUTPUT_DIR);
  } catch (error) {
    await fs.mkdir(OUTPUT_DIR, { recursive: true });
  }
}

async function setupRedis() {
  try {
    await redisClient.connect();
    console.log("Connected to Redis");
  } catch (error) {
    console.error("Failed to connect to Redis:", error);
    throw error;
  }
}

async function setupRabbitMQ() {
  try {
    connection = await amqp.connect(RABBITMQ_URL);
    channel = await connection.createChannel();

    await channel.assertQueue(CONVERSION_QUEUE, { durable: true });
    await channel.assertExchange(STATUS_EXCHANGE, "direct", { durable: true });
    await channel.assertQueue(STATUS_QUEUE, { durable: true });
    await channel.bindQueue(STATUS_QUEUE, STATUS_EXCHANGE, "status");

    channel.consume(STATUS_QUEUE, async (msg) => {
      if (msg !== null) {
        const statusUpdate = JSON.parse(msg.content.toString());
        await setJobStatus(statusUpdate.jobId, {
          ...statusUpdate,
          updatedAt: new Date().toISOString(),
        });
        channel.ack(msg);
      }
    });

    console.log("Connected to RabbitMQ");
  } catch (error) {
    console.error("Failed to connect to RabbitMQ:", error);
    throw error;
  }
}

async function getJobStatus(jobId) {
  try {
    const statusData = await redisClient.hGetAll(
      `${JOB_STATUS_PREFIX}${jobId}`
    );
    if (Object.keys(statusData).length === 0) {
      return null;
    }
    return statusData;
  } catch (error) {
    console.error(`Error getting job status for ${jobId}:`, error);
    return null;
  }
}

async function setJobStatus(jobId, statusData) {
  try {
    await redisClient.hSet(`${JOB_STATUS_PREFIX}${jobId}`, statusData);
    await redisClient.expire(`${JOB_STATUS_PREFIX}${jobId}`, 7 * 24 * 60 * 60);
  } catch (error) {
    console.error(`Error setting job status for ${jobId}:`, error);
  }
}

connection?.on("error", (err) => {
  console.error("RabbitMQ connection error:", err);
});

connection?.on("close", () => {
  console.log("RabbitMQ connection closed");
});

app.post("/convert", async (req, res) => {
  try {
    const jsonData = req.body;

    if (!jsonData || !jsonData.content || !jsonData.content.widgets) {
      return res.status(400).json({
        error: "Invalid JSON format. Expected JSON with content.widgets array",
      });
    }

    await ensureDirectories();

    const jobId = uuidv4();
    const outputPath = path.join(OUTPUT_DIR, `output_${jobId}.pptx`);

    const jobMessage = {
      jobId: jobId,
      jsonData: jsonData,
      outputPath: outputPath,
      createdAt: new Date().toISOString(),
      retryCount: 0,
    };

    await setJobStatus(jobId, {
      status: "queued",
      queuedAt: new Date().toISOString(),
      createdAt: jobMessage.createdAt,
    });

    const messageBuffer = Buffer.from(JSON.stringify(jobMessage));
    await channel.sendToQueue(CONVERSION_QUEUE, messageBuffer, {
      persistent: true,
      messageId: jobId,
      timestamp: Date.now(),
    });

    console.log(`Queued conversion job ${jobId}`);

    res.json({
      success: true,
      jobId: jobId,
      status: "queued",
      message: "Conversion job has been queued for processing",
      statusUrl: `/status/${jobId}`,
    });
  } catch (error) {
    console.error("Error queuing conversion job:", error);
    res.status(500).json({
      error: "Failed to queue conversion job",
      details: error.message,
    });
  }
});

app.get("/status/:jobId", async (req, res) => {
  try {
    const jobId = req.params.jobId;
    const status = await getJobStatus(jobId);

    if (!status) {
      return res.status(404).json({
        error: "Job not found",
      });
    }

    res.json({
      jobId: jobId,
      ...status,
    });
  } catch (error) {
    console.error(`Error getting status for job ${req.params.jobId}:`, error);
    res.status(500).json({
      error: "Failed to get job status",
    });
  }
});

app.get("/health", (req, res) => {
  res.json({
    status: "OK",
    timestamp: new Date().toISOString(),
    rabbitmq:
      connection && !connection.connection.stream.destroyed
        ? "connected"
        : "disconnected",
    redis: redisClient.isOpen ? "connected" : "disconnected",
  });
});

async function gracefulShutdown() {
  console.log("Shutting down gracefully...");
  try {
    if (channel) {
      await channel.close();
    }
    if (connection) {
      await connection.close();
    }
    if (redisClient.isOpen) {
      await redisClient.quit();
    }
  } catch (error) {
    console.error("Error during shutdown:", error);
  }
  process.exit(0);
}

process.on("SIGTERM", gracefulShutdown);
process.on("SIGINT", gracefulShutdown);

async function startServer() {
  await setupRedis();
  await setupRabbitMQ();
  await ensureDirectories();

  app.listen(PORT, () => {
    console.log(`Server running on port ${PORT}`);
    console.log(`Output directory: ${OUTPUT_DIR}`);
    console.log(`RabbitMQ URL: ${RABBITMQ_URL}`);
    console.log(`Redis URL: ${REDIS_URL}`);
  });
}

startServer().catch(console.error);
