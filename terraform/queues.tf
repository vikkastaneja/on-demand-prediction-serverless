resource "aws_sqs_queue" "training_dlq" {
  name = "training-jobs-dlq"
}

resource "aws_sqs_queue" "training" {
  name                       = "training-jobs"
  visibility_timeout_seconds = 360

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.training_dlq.arn
    maxReceiveCount     = 3
  })
}

resource "aws_sqs_queue" "deletions_dlq" {
  name = "tenant-deletions-dlq"
}

resource "aws_sqs_queue" "deletions" {
  name                       = "tenant-deletions"
  visibility_timeout_seconds = 300

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.deletions_dlq.arn
    maxReceiveCount     = 3
  })
}