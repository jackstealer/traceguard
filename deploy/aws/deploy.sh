#!/usr/bin/env bash
# Deploy TraceGuard to AWS: one EC2 instance running the Docker Compose stack, CloudFront in front for HTTPS.
# Needs the AWS CLI signed in (aws login / aws sso login). Run from the repository root:
#   bash deploy/aws/deploy.sh            (defaults: ap-south-1, t3.small)
#   REGION=us-east-1 INSTANCE_TYPE=t3.medium bash deploy/aws/deploy.sh
# Re-running updates the code on the existing instance. Remove everything with deploy/aws/teardown.sh.
set -euo pipefail
NAME=${NAME:-traceguard}
REGION=${REGION:-ap-south-1}
INSTANCE_TYPE=${INSTANCE_TYPE:-t3.small}
DISK_GB=${DISK_GB:-30}
export AWS_REGION=$REGION AWS_PAGER=""
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
tag() { echo "ResourceType=$1,Tags=[{Key=Name,Value=$NAME},{Key=app,Value=$NAME}]"; }

ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="$NAME-deploy-$ACCOUNT-$REGION"
echo "Account $ACCOUNT, region $REGION, bucket $BUCKET"

# 1. Code bundle (no secrets, virtualenvs, node_modules or local data) to a private bucket.
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
# The AWS CLI on Windows reads file:// paths natively, not Git Bash paths.
FTMP=$TMP; command -v cygpath >/dev/null && FTMP=$(cygpath -m "$TMP")
tar -czf "$TMP/traceguard.tgz" -C "$ROOT" --exclude=.env --exclude='*/.env' --exclude=.venv --exclude=node_modules \
  --exclude=dist --exclude=data --exclude=test-results --exclude=playwright-report --exclude=__pycache__ \
  --exclude=.pytest_cache --exclude='*.db' --exclude='*.sqlite' --exclude=.git --exclude=deploy .
if ! aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  if [ "$REGION" = us-east-1 ]; then aws s3api create-bucket --bucket "$BUCKET" >/dev/null
  else aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null; fi
  aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
fi
aws s3 cp "$TMP/traceguard.tgz" "s3://$BUCKET/traceguard.tgz" --only-show-errors

# Backups go to their own bucket, which teardown.sh keeps. Old copies expire after BACKUP_S3_DAYS days.
BACKUPS="$NAME-backups-$ACCOUNT-$REGION"
if ! aws s3api head-bucket --bucket "$BACKUPS" 2>/dev/null; then
  if [ "$REGION" = us-east-1 ]; then aws s3api create-bucket --bucket "$BACKUPS" >/dev/null
  else aws s3api create-bucket --bucket "$BACKUPS" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null; fi
fi
aws s3api put-public-access-block --bucket "$BACKUPS" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$BACKUPS" --versioning-configuration Status=Enabled
aws s3api put-bucket-lifecycle-configuration --bucket "$BACKUPS" --lifecycle-configuration "{\"Rules\":[{\"ID\":\"expire\",
  \"Status\":\"Enabled\",\"Filter\":{},\"Expiration\":{\"Days\":${BACKUP_S3_DAYS:-35}},
  \"NoncurrentVersionExpiration\":{\"NoncurrentDays\":7},\"AbortIncompleteMultipartUpload\":{\"DaysAfterInitiation\":2}}]}" >/dev/null

# 2. Instance role: SSM Session Manager (no SSH keys or open port 22), read the bundle, store generated secrets.
ROLE=$NAME-ec2
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
  aws iam create-instance-profile --instance-profile-name "$ROLE" >/dev/null
  aws iam add-role-to-instance-profile --instance-profile-name "$ROLE" --role-name "$ROLE"
  sleep 10  # instance profiles take a moment to become usable
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name "$NAME-app" --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[
  {\"Effect\":\"Allow\",\"Action\":\"s3:GetObject\",\"Resource\":\"arn:aws:s3:::$BUCKET/*\"},
  {\"Effect\":\"Allow\",\"Action\":\"s3:PutObject\",\"Resource\":\"arn:aws:s3:::$BACKUPS/*\"},
  {\"Effect\":\"Allow\",\"Action\":\"ssm:PutParameter\",\"Resource\":\"arn:aws:ssm:$REGION:$ACCOUNT:parameter/$NAME/*\"}]}"

# 3. Security group: port 8080 open to CloudFront's origin-facing addresses only.
VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values="$NAME-web" Name=vpc-id,Values="$VPC" \
  --query 'SecurityGroups[0].GroupId' --output text)
if [ "$SG" = None ]; then
  SG=$(aws ec2 create-security-group --group-name "$NAME-web" --description "TraceGuard, CloudFront only" \
    --vpc-id "$VPC" --tag-specifications "$(tag security-group)" --query GroupId --output text)
  PL=$(aws ec2 describe-managed-prefix-lists --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
    --query 'PrefixLists[0].PrefixListId' --output text)
  aws ec2 authorize-security-group-ingress --group-id "$SG" \
    --ip-permissions "IpProtocol=tcp,FromPort=8080,ToPort=8080,PrefixListIds=[{PrefixListId=$PL}]" >/dev/null
fi

# 4. Instance (created once; later runs only push new code).
IID=$(aws ec2 describe-instances --filters Name=tag:app,Values="$NAME" Name=instance-state-name,Values=pending,running,stopped \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
if [ "$IID" = None ]; then
  # Some accounts (AWS Settings projects) cannot read AWS's public SSM parameters: fall back to the newest image.
  AMI=$(aws ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 --query Parameter.Value --output text 2>/dev/null) \
    || AMI=$(aws ec2 describe-images --owners amazon --filters 'Name=name,Values=al2023-ami-2023*-kernel-*-x86_64' 'Name=state,Values=available' \
         --query 'sort_by(Images,&CreationDate)[-1].ImageId' --output text)
  sed -e "s|__BUCKET__|$BUCKET|; s|__BACKUPS__|$BACKUPS|; s|__REGION__|$REGION|; s|__NAME__|$NAME|" "$HERE/user-data.sh" > "$TMP/user-data.sh"
  IID=$(MSYS_NO_PATHCONV=1 aws ec2 run-instances --image-id "$AMI" --instance-type "$INSTANCE_TYPE" --security-group-ids "$SG" \
    --iam-instance-profile Name="$ROLE" --user-data "file://$FTMP/user-data.sh" \
    --metadata-options HttpTokens=required \
    --block-device-mappings "DeviceName=/dev/xvda,Ebs={VolumeSize=$DISK_GB,VolumeType=gp3,Encrypted=true,DeleteOnTermination=false}" \
    --tag-specifications "$(tag instance)" "$(tag volume)" --query 'Instances[0].InstanceId' --output text)
  echo "Started instance $IID; first boot builds the images (about 10 minutes)"
  aws ec2 wait instance-running --instance-ids "$IID"
else
  echo "Updating code on $IID"
  aws ssm send-command --instance-ids "$IID" --document-name AWS-RunShellScript --comment "$NAME update" --parameters \
    'commands=["traceguard-fetch && cd /opt/traceguard && docker compose up -d --build && bash backend/scripts/backup-s3.sh --install '"$BACKUPS $REGION"'"]' >/dev/null
fi
HOST=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].PublicDnsName' --output text)

# 5. CloudFront: HTTPS on a *.cloudfront.net address, nothing cached, every method and header passed to the app.
DIST=$(aws cloudfront list-distributions --query "DistributionList.Items[?Comment=='$NAME'].Id | [0]" --output text)
if [ "$DIST" = None ] || [ -z "$DIST" ]; then
  cat > "$TMP/cf.json" <<EOF
{"CallerReference":"$NAME-$(date +%s)","Comment":"$NAME","Enabled":true,"PriceClass":"PriceClass_200","HttpVersion":"http2",
 "Origins":{"Quantity":1,"Items":[{"Id":"app","DomainName":"$HOST",
   "CustomOriginConfig":{"HTTPPort":8080,"HTTPSPort":443,"OriginProtocolPolicy":"http-only","OriginReadTimeout":60,
     "OriginSslProtocols":{"Quantity":1,"Items":["TLSv1.2"]}}}]},
 "DefaultCacheBehavior":{"TargetOriginId":"app","ViewerProtocolPolicy":"redirect-to-https","Compress":true,
   "CachePolicyId":"4135ea2d-6df8-44a3-9df3-4b5a84be39ad","OriginRequestPolicyId":"b689b0a8-53d0-40ab-baf2-68738e2966ac",
   "AllowedMethods":{"Quantity":7,"Items":["GET","HEAD","OPTIONS","PUT","POST","PATCH","DELETE"],
     "CachedMethods":{"Quantity":2,"Items":["GET","HEAD"]}}}}
EOF
  DIST=$(aws cloudfront create-distribution --distribution-config "file://$FTMP/cf.json" --query Distribution.Id --output text)
fi
URL=https://$(aws cloudfront get-distribution --id "$DIST" --query Distribution.DomainName --output text)

cat <<EOF

TraceGuard is deploying.
  URL:       $URL   (CloudFront takes 5-15 minutes to go live; first boot builds for about 10)
  Instance:  $IID   (shell: aws ssm start-session --target $IID --region $REGION)
  Admin:     username "admin"; password once setup finishes:
             aws ssm get-parameter --name /$NAME/admin-password --with-decryption --query Parameter.Value --output text --region $REGION
  Setup log: sudo tail -f /var/log/traceguard-setup.log   (inside the SSM session)
Sign in, change the admin password under Account, then delete the stored copy:
  aws ssm delete-parameter --name /$NAME/admin-password --region $REGION
Keep /$NAME/data-encryption-key: without it the encrypted fields cannot be read.
EOF
