aws iam put-role-policy --role-name einstein-register --policy-name RegisterAccess --policy-document "file://register-policy.json"
aws iam list-role-policies --role-name einstein-register
aws iam get-role-policy --role-name einstein-register --policy-name RegisterAccess
