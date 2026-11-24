$r = "us-west-2"

aws sqs create-queue --queue-name training-jobs --attributes "file://training-attrs.json" --region $r

aws sqs create-queue --queue-name tenant-deletions --attributes "file://deletions-attrs.json" --region $r

# verify
$u = aws sqs get-queue-url --queue-name training-jobs --region $r --query QueueUrl --output text

aws sqs get-queue-attributes --queue-url $u --attribute-names All --region $r

$u = aws sqs get-queue-url --queue-name tenant-deletions --region us-west-2 --query QueueUrl --output text
aws sqs get-queue-attributes --queue-url $u --attribute-names All --region us-west-2