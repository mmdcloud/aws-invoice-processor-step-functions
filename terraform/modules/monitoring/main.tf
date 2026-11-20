data "aws_region" "current" {}

# SQS Dead Letter Queue Alarm (Triggers when any messages enter DLQ)
resource "aws_cloudwatch_metric_alarm" "dlq_messages_alarm" {
  alarm_name          = "${var.prefix}-dlq-messages-visible"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 1
  alarm_description   = "Triggers when any failed invoice events enter the Dead Letter Queue."
  alarm_actions       = var.alarm_sns_topic_arns
  ok_actions          = var.alarm_sns_topic_arns

  dimensions = {
    QueueName = var.sqs_dlq_name
  }
}

# Step Functions Failure Alarm
resource "aws_cloudwatch_metric_alarm" "step_function_failures_alarm" {
  alarm_name          = "${var.prefix}-step-function-executions-failed"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "ExecutionsFailed"
  namespace           = "AWS/States"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Triggers when an invoice processing state machine execution fails."
  alarm_actions       = var.alarm_sns_topic_arns
  ok_actions          = var.alarm_sns_topic_arns

  dimensions = {
    StateMachineArn = var.step_function_arn
  }
}

# Lambda Execution Errors Alarms
resource "aws_cloudwatch_metric_alarm" "lambda_errors_alarm" {
  count               = length(var.lambda_function_names)
  alarm_name          = "${var.prefix}-${var.lambda_function_names[count.index]}-errors"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "Sum"
  threshold           = 1
  alarm_description   = "Triggers when Lambda ${var.lambda_function_names[count.index]} encounters execution errors."
  alarm_actions       = var.alarm_sns_topic_arns

  dimensions = {
    FunctionName = var.lambda_function_names[count.index]
  }
}

# Comprehensive Operational CloudWatch Dashboard
resource "aws_cloudwatch_dashboard" "pipeline_dashboard" {
  dashboard_name = "${var.prefix}-pipeline-dashboard"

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
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.sqs_queue_name, { "stat" : "Maximum", "label" : "Queue Depth (Incoming)" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.sqs_dlq_name, { "stat" : "Maximum", "color" : "#d62728", "label" : "DLQ Depth (Failures)" }]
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
            ["AWS/States", "ExecutionsStarted", "StateMachineArn", var.step_function_arn, { "stat" : "Sum", "label" : "Started" }],
            ["AWS/States", "ExecutionsSucceeded", "StateMachineArn", var.step_function_arn, { "stat" : "Sum", "color" : "#2ca02c", "label" : "Succeeded" }],
            ["AWS/States", "ExecutionsFailed", "StateMachineArn", var.step_function_arn, { "stat" : "Sum", "color" : "#d62728", "label" : "Failed" }]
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
            for fn in var.lambda_function_names :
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
            for fn in var.lambda_function_names :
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
            ["AWS/DynamoDB", "ConsumedReadCapacityUnits", "TableName", var.dynamodb_table_name, { "stat" : "Sum", "label" : "Consumed Read Units" }],
            ["AWS/DynamoDB", "ConsumedWriteCapacityUnits", "TableName", var.dynamodb_table_name, { "stat" : "Sum", "label" : "Consumed Write Units" }]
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
