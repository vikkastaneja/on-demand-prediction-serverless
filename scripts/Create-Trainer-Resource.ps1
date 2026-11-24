aws iam put-role-policy --role-name einstein-trainer --policy-name TrainerAccess --policy-document "file://trainer-policy.json"
aws iam list-role-policies --role-name einstein-trainer
aws iam get-role-policy --role-name einstein-trainer --policy-name TrainerAccess
