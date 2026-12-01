output "name" {
  value = aws_cloudwatch_metric_alarm.alarm.alarm_name
}

output "arn" {
  value = aws_cloudwatch_metric_alarm.alarm.arn
}
