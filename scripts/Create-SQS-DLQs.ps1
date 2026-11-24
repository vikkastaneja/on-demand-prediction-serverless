$r = "us-west-2"

aws sqs create-queue --queue-name training-jobs-dlq --region $r

aws sqs create-queue --queue-name tenant-deletions-dlq --region $r

$dlq1 = aws sqs get-queue-attributes --queue-url (aws sqs get-queue-url --queue-name training-jobs-dlq --region $r --query QueueUrl --output text) --attribute-names QueueArn --region $r --query Attributes.QueueArn --output text
$dlq2 = aws sqs get-queue-attributes --queue-url (aws sqs get-queue-url --queue-name tenant-deletions-dlq --region $r --query QueueUrl --output text) --attribute-names QueueArn --region $r --query Attributes.QueueArn --output text

$dlq1; $dlq2
