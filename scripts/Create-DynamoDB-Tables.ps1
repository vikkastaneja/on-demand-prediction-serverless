aws dynamodb create-table --table-name tenants --attribute-definitions AttributeName=tenant_id,AttributeType=S --key-schema AttributeName=tenant_id,KeyType=HASH --billing-mode PAY_PER_REQUEST --region us-west-2

aws dynamodb create-table --table-name models --attribute-definitions AttributeName=tenant_id,AttributeType=S AttributeName=version,AttributeType=S --key-schema AttributeName=tenant_id,KeyType=HASH AttributeName=version,KeyType=RANGE --billing-mode PAY_PER_REQUEST --region us-west-2

aws dynamodb list-tables --region us-west-2
