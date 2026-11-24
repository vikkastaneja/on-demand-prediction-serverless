$suffix = -join ((97..122) + (48..57) | Get-Random -Count 6 | % {[char]$_})
$bucket = "einstein-lite-$suffix"
$bucket
aws s3api create-bucket --bucket $bucket --region us-west-2 --create-bucket-configuration LocationConstraint=us-west-2
aws s3api put-public-access-block --bucket $bucket --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api get-public-access-block --bucket $bucket
