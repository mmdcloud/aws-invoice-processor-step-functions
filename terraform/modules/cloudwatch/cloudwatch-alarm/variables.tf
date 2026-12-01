variable "dimensions" {}
variable "alarm_name" {}
variable "comparison_operator" {}
variable "evaluation_periods" {}
variable "metric_name" {}
variable "namespace" {}
variable "period" {}
variable "statistic" {
  default = ""
}
variable "threshold" {}
variable "alarm_description" {
  default = null
}
variable "alarm_actions" {
  default = []
}
variable "ok_actions" {
  default = []
}
variable "extended_statistic" {
  default = ""
}
