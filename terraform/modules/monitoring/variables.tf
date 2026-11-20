variable "prefix" {
  type        = string
  default     = "invoice-processor"
  description = "Prefix identifier for CloudWatch alarms and dashboard"
}

variable "alarm_sns_topic_arns" {
  type        = list(string)
  default     = []
  description = "List of SNS topic ARNs to notify when CloudWatch alarms trigger"
}

variable "sqs_dlq_name" {
  type        = string
  description = "The name of the SQS Dead Letter Queue to monitor"
}

variable "sqs_queue_name" {
  type        = string
  description = "The name of the primary SQS document event queue"
}

variable "step_function_arn" {
  type        = string
  description = "The ARN of the Step Function state machine"
}

variable "step_function_name" {
  type        = string
  description = "The name of the Step Function state machine"
}

variable "lambda_function_names" {
  type        = list(string)
  default     = []
  description = "List of Lambda function names to monitor for errors"
}

variable "dynamodb_table_name" {
  type        = string
  description = "The name of the DynamoDB table storing invoice records"
}
