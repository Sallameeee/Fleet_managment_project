resource "aws_cloudwatch_log_group" "app" {
  name              = local.log_group
  retention_in_days = 30
}

resource "aws_sns_topic" "alarms" {
  name = "${local.prefix}-alarms"
}

resource "aws_sns_topic_subscription" "alarm_email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

locals {
  alarms = {
    cpu-high = {
      namespace = "AWS/EC2", metric = "CPUUtilization", stat = "Average",
      threshold = 80, periods = 3, period = 300, op = "GreaterThanThreshold",
      text      = "CPU above 80% for 15 minutes: time for a bigger instance or a second host."
    }
    status-check = {
      namespace = "AWS/EC2", metric = "StatusCheckFailed", stat = "Maximum",
      threshold = 0, periods = 2, period = 60, op = "GreaterThanThreshold",
      text      = "The instance failed an EC2 status check."
    }
    memory-high = {
      namespace = "CWAgent", metric = "mem_used_percent", stat = "Average",
      threshold = 90, periods = 3, period = 300, op = "GreaterThanThreshold",
      text      = "Memory above 90% for 15 minutes."
    }
    disk-high = {
      namespace = "CWAgent", metric = "disk_used_percent", stat = "Maximum",
      threshold = 85, periods = 1, period = 300, op = "GreaterThanThreshold",
      text      = "Root disk above 85%: prune images or grow volume_size."
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "host" {
  for_each = local.alarms

  alarm_name          = "${local.prefix}-${each.key}"
  alarm_description   = each.value.text
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  statistic           = each.value.stat
  period              = each.value.period
  evaluation_periods  = each.value.periods
  threshold           = each.value.threshold
  comparison_operator = each.value.op
  treat_missing_data  = each.key == "status-check" ? "breaching" : "missing"
  dimensions          = { InstanceId = module.ec2.instance_id }
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}
