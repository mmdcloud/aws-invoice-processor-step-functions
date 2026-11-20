output "dashboard_name" {
  description = "Name of the CloudWatch operational dashboard"
  value       = aws_cloudwatch_dashboard.pipeline_dashboard.dashboard_name
}

output "dashboard_arn" {
  description = "ARN of the CloudWatch operational dashboard"
  value       = aws_cloudwatch_dashboard.pipeline_dashboard.dashboard_arn
}

output "dlq_alarm_arn" {
  description = "ARN of the SQS Dead Letter Queue CloudWatch alarm"
  value       = aws_cloudwatch_metric_alarm.dlq_messages_alarm.arn
}

output "step_function_alarm_arn" {
  description = "ARN of the Step Functions execution failure CloudWatch alarm"
  value       = aws_cloudwatch_metric_alarm.step_function_failures_alarm.arn
}
