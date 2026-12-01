
data "aws_region" "current" {}

resource "random_id" "id" {
  byte_length = 8
}

# -----------------------------------------------------------------------------------------
# SNS Configuration
# -----------------------------------------------------------------------------------------
module "invalid_invoice_error_topic" {
  source     = "./modules/sns"
  topic_name = "invalid-invoice-error-topic"
  subscriptions = [
    {
      protocol = "email"
      endpoint = var.notification_email
    }
  ]
}

module "data_storage_failure_topic" {
  source     = "./modules/sns"
  topic_name = "data-storage-failure-topic"
  subscriptions = [
    {
      protocol = "email"
      endpoint = var.notification_email
    }
  ]
}

# -----------------------------------------------------------------------------------------
# VPC Configuration
# -----------------------------------------------------------------------------------------
module "vpc" {
  source                  = "./modules/vpc"
  vpc_name                = "vpc"
  vpc_cidr                = "10.0.0.0/16"
  azs                     = var.azs
  public_subnets          = var.public_subnets
  private_subnets         = var.private_subnets
  enable_dns_hostnames    = true
  enable_dns_support      = true
  create_igw              = true
  map_public_ip_on_launch = true
  enable_nat_gateway      = false
  single_nat_gateway      = false
  one_nat_gateway_per_az  = false
  tags = {
    Project = "invoice-processor"
  }
}

# -----------------------------------------------------------------------------------------
# DynamoDb Configuration
# -----------------------------------------------------------------------------------------
module "invoice_records_dynamodb" {
  source = "./modules/dynamodb"
  name   = "invoice-records"
  attributes = [
    {
      name = "RecordId"
      type = "S"
    },
    {
      name = "filename"
      type = "S"
    }
  ]
  billing_mode           = "PAY_PER_REQUEST"
  hash_key               = "RecordId"
  range_key              = "filename"
  ttl_attribute_name     = "TimeToExist"
  ttl_attribute_enabled  = true
  point_in_time_recovery = true
  server_side_encryption = true
}

# -----------------------------------------------------------------------------------------
# S3 Configuration
# -----------------------------------------------------------------------------------------
module "invoices_bucket" {
  source             = "./modules/s3"
  bucket_name        = "invoices-${random_id.id.hex}"
  objects            = []
  versioning_enabled = "Enabled"
  cors = [
    {
      allowed_headers = ["*"]
      allowed_methods = ["PUT", "GET"]
      allowed_origins = ["*"]
      max_age_seconds = 3000
    }
  ]
  bucket_policy = ""
  enforce_tls   = true
  force_destroy = true
  bucket_notification = {
    queue = [
      {
        queue_arn = module.document_event_queue.arn
        events    = ["s3:ObjectCreated:*"]
      }
    ]
    lambda_function = []
  }
  depends_on = [module.document_event_queue]
}

module "extract_table_data_function_code" {
  source      = "./modules/s3"
  bucket_name = "extract-table-data-source-code--${random_id.id.hex}"
  objects = [
    {
      key    = "extract_table_data.zip"
      source = "./files/extract_table_data.zip"
    }
  ]
  bucket_policy      = ""
  enforce_tls        = true
  cors               = []
  versioning_enabled = "Enabled"
  force_destroy      = true
}

module "table_sanity_check_function_code" {
  source      = "./modules/s3"
  bucket_name = "table-sanity-check-source-code--${random_id.id.hex}"
  objects = [
    {
      key    = "table_sanity_check.zip"
      source = "./files/table_sanity_check.zip"
    }
  ]
  bucket_policy      = ""
  enforce_tls        = true
  cors               = []
  versioning_enabled = "Enabled"
  force_destroy      = true
}

module "start_step_function_code" {
  source      = "./modules/s3"
  bucket_name = "start-step-function-source-code--${random_id.id.hex}"
  objects = [
    {
      key    = "start_step_function.zip"
      source = "./files/start_step_function.zip"
    }
  ]
  bucket_policy      = ""
  enforce_tls        = true
  cors               = []
  versioning_enabled = "Enabled"
  force_destroy      = true
}

# -----------------------------------------------------------------------------------------
# SQS Configuration
# -----------------------------------------------------------------------------------------
resource "aws_lambda_event_source_mapping" "document_event_queue_trigger" {
  event_source_arn                   = module.document_event_queue.arn
  function_name                      = module.start_step_function_lambda.arn
  enabled                            = true
  batch_size                         = 10
  maximum_batching_window_in_seconds = 60
  function_response_types            = ["ReportBatchItemFailures"]
}

# Dead Letter Queue for failed S3 events
module "document_event_dlq" {
  source                           = "./modules/sqs"
  queue_name                       = "document-event-dlq"
  delay_seconds                    = 0
  max_message_size                 = 262144
  message_retention_seconds        = 1209600 # 14 days
  visibility_timeout_seconds       = 180
  receive_wait_time_seconds        = 20
  sqs_managed_sse_enabled          = true
  enforce_tls                      = true
  redrive_permission               = "byQueue"
  redrive_allow_source_queue_names = ["document-event-queue"]
}

# Main SQS Queue for buffering S3 events
module "document_event_queue" {
  source                     = "./modules/sqs"
  queue_name                 = "document-event-queue"
  delay_seconds              = 0
  max_message_size           = 262144
  message_retention_seconds  = 345600 # 4 days
  visibility_timeout_seconds = 180
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true
  enforce_tls                = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = module.document_event_dlq.arn
    maxReceiveCount     = 3
  })
  queue_policy_statements = {
    allow_s3_events = {
      sid     = "AllowS3EventsToSendMessages"
      effect  = "Allow"
      actions = ["sqs:SendMessage"]
      principals = [
        {
          type        = "Service"
          identifiers = ["s3.amazonaws.com"]
        }
      ]
      conditions = [
        {
          test     = "ArnEquals"
          variable = "aws:SourceArn"
          values   = ["arn:aws:s3:::invoices-${random_id.id.hex}"]
        }
      ]
    }
  }
}

# -----------------------------------------------------------------------------------------
# IAM Roles & Least-Privilege Policies
# -----------------------------------------------------------------------------------------
module "step_function_iam_role" {
  source             = "./modules/iam"
  role_name          = "step_function_iam_role"
  role_description   = "step_function_iam_role"
  policy_name        = "step_function_iam_policy"
  policy_description = "step_function_iam_policy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Principal = {
          Service = "states.amazonaws.com"
        }
        Effect = "Allow"
      }
    ]
  })
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "lambda:InvokeFunction"
        ]
        Resource = [
          module.table_sanity_check_function.arn,
          module.extract_table_data_function.arn,
          "${module.table_sanity_check_function.arn}:*",
          "${module.extract_table_data_function.arn}:*"
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "sns:Publish"
        ]
        Resource = [
          module.invalid_invoice_error_topic.topic_arn,
          module.data_storage_failure_topic.topic_arn
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogDelivery",
          "logs:GetLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery",
          "logs:ListLogDeliveries",
          "logs:PutResourcePolicy",
          "logs:DescribeResourcePolicies",
          "logs:DescribeLogGroups"
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:log-group:/aws/vendedlogs/states/*"
      },
      {
        Effect = "Allow"
        Action = [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords",
          "xray:GetSamplingRules",
          "xray:GetSamplingTargets"
        ]
        Resource = "*"
      }
    ]
  })
}

# -----------------------------------------------------------------------------------------
# Step Function Configuration
# -----------------------------------------------------------------------------------------
module "step_function" {
  source   = "./modules/step-function"
  name     = "InvoiceProcessingWorkflow"
  role_arn = module.step_function_iam_role.arn
  definition = templatefile("${path.module}/files/step-function-definition.json", {
    table_sanity_check_function_arn = module.table_sanity_check_function.arn
    extract_table_data_function_arn = module.extract_table_data_function.arn
    invalid_invoice_error_topic_arn = module.invalid_invoice_error_topic.topic_arn
    data_storage_failure_topic_arn  = module.data_storage_failure_topic.topic_arn
  })
}

# -----------------------------------------------------------------------------------------
# Lambda Configuration
# -----------------------------------------------------------------------------------------
module "lambda_function_iam_role" {
  source             = "./modules/iam"
  role_name          = "lambda-function-iam-role"
  role_description   = "lambda-function-iam-role"
  policy_name        = "lambda-function-iam-policy"
  policy_description = "lambda-function-iam-policy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
        Effect = "Allow"
      }
    ]
  })
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:log-group:/aws/lambda/*"
      },
      {
        Effect = "Allow"
        Action = [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords"
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "textract:AnalyzeDocument"
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:HeadObject",
          "s3:ListBucket"
        ]
        Resource = [
          module.invoices_bucket.arn,
          "${module.invoices_bucket.arn}/*"
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:PutItem",
          "dynamodb:GetItem",
          "dynamodb:UpdateItem",
          "dynamodb:Query"
        ]
        Resource = module.invoice_records_dynamodb.arn
      }
    ]
  })
}

module "start_step_function_iam_role" {
  source             = "./modules/iam"
  role_name          = "start-step-function-iam-role"
  role_description   = "start-step-function-iam-role"
  policy_name        = "start-step-function-iam-policy"
  policy_description = "start-step-function-iam-policy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
        Effect = "Allow"
      }
    ]
  })
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:log-group:/aws/lambda/*"
      },
      {
        Effect = "Allow"
        Action = [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords"
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "sqs:DeleteMessage",
          "sqs:GetQueueAttributes",
          "sqs:ReceiveMessage"
        ]
        Resource = module.document_event_queue.arn
      },
      {
        Effect = "Allow"
        Action = [
          "states:StartExecution"
        ]
        Resource = module.step_function.arn
      }
    ]
  })
}

module "table_sanity_check_function" {
  source                = "./modules/lambda"
  function_name         = "table-sanity-check"
  role_arn              = module.lambda_function_iam_role.arn
  permissions           = []
  env_variables         = {}
  timeout               = 60
  memory_size           = 512
  tracing_mode          = "Active"
  log_retention_in_days = 30
  handler               = "table_sanity_check.lambda_handler"
  runtime               = "python3.12"
  s3_bucket             = module.table_sanity_check_function_code.bucket
  s3_key                = "table_sanity_check.zip"
  depends_on            = [module.table_sanity_check_function_code]
}

module "extract_table_data_function" {
  source                = "./modules/lambda"
  function_name         = "extract-table-data"
  role_arn              = module.lambda_function_iam_role.arn
  permissions           = []
  timeout               = 120
  memory_size           = 512
  tracing_mode          = "Active"
  log_retention_in_days = 30
  env_variables = {
    DYNAMODB_TABLE = module.invoice_records_dynamodb.name
  }
  handler    = "extract_table_data.lambda_handler"
  runtime    = "python3.12"
  s3_bucket  = module.extract_table_data_function_code.bucket
  s3_key     = "extract_table_data.zip"
  depends_on = [module.extract_table_data_function_code]
}

module "start_step_function_lambda" {
  source                = "./modules/lambda"
  function_name         = "start-step-function"
  role_arn              = module.start_step_function_iam_role.arn
  permissions           = []
  timeout               = 60
  memory_size           = 256
  tracing_mode          = "Active"
  log_retention_in_days = 30
  env_variables = {
    STEP_FUNCTION_ARN = module.step_function.arn
  }
  handler    = "start_step_function.lambda_handler"
  runtime    = "python3.12"
  s3_bucket  = module.start_step_function_code.bucket
  s3_key     = "start_step_function.zip"
  depends_on = [module.start_step_function_code]
}

# -----------------------------------------------------------------------------------------
# Monitoring & Observability (CloudWatch Alarms & Operational Dashboard)
# -----------------------------------------------------------------------------------------
module "dlq_messages_alarm" {
  source              = "./modules/cloudwatch/cloudwatch-alarm"
  alarm_name          = "invoice-processor-dlq-messages-visible"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 1
  alarm_description   = "Triggers when any failed invoice events enter the Dead Letter Queue."
  alarm_actions       = [module.invalid_invoice_error_topic.topic_arn]
  ok_actions          = [module.invalid_invoice_error_topic.topic_arn]

  dimensions = {
    QueueName = module.document_event_dlq.name
  }
}

module "step_function_failures_alarm" {
  source              = "./modules/cloudwatch/cloudwatch-alarm"
  alarm_name          = "invoice-processor-step-function-executions-failed"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "ExecutionsFailed"
  namespace           = "AWS/States"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Triggers when an invoice processing state machine execution fails."
  alarm_actions       = [module.invalid_invoice_error_topic.topic_arn]
  ok_actions          = [module.invalid_invoice_error_topic.topic_arn]

  dimensions = {
    StateMachineArn = module.step_function.arn
  }
}

module "lambda_errors_alarm" {
  for_each = toset([
    "start-step-function",
    "table-sanity-check",
    "extract-table-data"
  ])
  source              = "./modules/cloudwatch/cloudwatch-alarm"
  alarm_name          = "invoice-processor-${each.value}-errors"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Triggers when Lambda ${each.value} encounters execution errors."
  alarm_actions       = [module.invalid_invoice_error_topic.topic_arn]
  ok_actions          = []

  dimensions = {
    FunctionName = each.value
  }
}

# Comprehensive Operational CloudWatch Dashboard
module "pipeline_dashboard" {
  source         = "./modules/cloudwatch/cloudwatch-dashboard"
  dashboard_name = "invoice-processor-pipeline-dashboard"

  dashboard_body = jsonencode({
    widgets = [
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 12
        height = 6
        properties = {
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", module.document_event_queue.name, { "stat" : "Maximum", "label" : "Queue Depth (Incoming)" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", module.document_event_dlq.name, { "stat" : "Maximum", "color" : "#d62728", "label" : "DLQ Depth (Failures)" }]
          ]
          period = 60
          region = data.aws_region.current.name
          title  = "SQS Queue Ingestion & DLQ Backlog"
          view   = "timeSeries"
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 12
        height = 6
        properties = {
          metrics = [
            ["AWS/States", "ExecutionsStarted", "StateMachineArn", module.step_function.arn, { "stat" : "Sum", "label" : "Started" }],
            ["AWS/States", "ExecutionsSucceeded", "StateMachineArn", module.step_function.arn, { "stat" : "Sum", "color" : "#2ca02c", "label" : "Succeeded" }],
            ["AWS/States", "ExecutionsFailed", "StateMachineArn", module.step_function.arn, { "stat" : "Sum", "color" : "#d62728", "label" : "Failed" }]
          ]
          period = 60
          region = data.aws_region.current.name
          title  = "Step Functions Execution Throughput & Success"
          view   = "timeSeries"
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 12
        height = 6
        properties = {
          metrics = [
            for fn in ["start-step-function", "table-sanity-check", "extract-table-data"] :
            ["AWS/Lambda", "Invocations", "FunctionName", fn, { "stat" : "Sum", "label" : "${fn} Invocations" }]
          ]
          period = 60
          region = data.aws_region.current.name
          title  = "Lambda Invocations"
          view   = "timeSeries"
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 6
        width  = 12
        height = 6
        properties = {
          metrics = [
            for fn in ["start-step-function", "table-sanity-check", "extract-table-data"] :
            ["AWS/Lambda", "Errors", "FunctionName", fn, { "stat" : "Sum", "color" : "#d62728", "label" : "${fn} Errors" }]
          ]
          period = 60
          region = data.aws_region.current.name
          title  = "Lambda Execution Errors"
          view   = "timeSeries"
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 12
        width  = 24
        height = 6
        properties = {
          metrics = [
            ["AWS/DynamoDB", "ConsumedReadCapacityUnits", "TableName", module.invoice_records_dynamodb.name, { "stat" : "Sum", "label" : "Consumed Read Units" }],
            ["AWS/DynamoDB", "ConsumedWriteCapacityUnits", "TableName", module.invoice_records_dynamodb.name, { "stat" : "Sum", "label" : "Consumed Write Units" }]
          ]
          period = 60
          region = data.aws_region.current.name
          title  = "DynamoDB Consumed Read / Write Throughput"
          view   = "timeSeries"
        }
      }
    ]
  })
}