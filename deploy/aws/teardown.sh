#!/usr/bin/env bash
# Remove what deploy.sh created. The data volume is kept (it holds the database) unless DELETE_DATA=yes.
set -euo pipefail
NAME=${NAME:-traceguard}; REGION=${REGION:-ap-south-1}
export AWS_REGION=$REGION AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="$NAME-deploy-$ACCOUNT-$REGION"

# A managed database holds the live data and is billed until deleted, so it is never removed automatically.
if aws rds describe-db-instances --db-instance-identifier "$NAME" >/dev/null 2>&1; then
  echo "RDS database '$NAME' still exists. Delete it first (this keeps a final snapshot), wait for it to finish, then run this again:"
  echo "  aws rds modify-db-instance --region $REGION --db-instance-identifier $NAME --no-deletion-protection --apply-immediately"
  echo "  aws rds delete-db-instance --region $REGION --db-instance-identifier $NAME --final-db-snapshot-identifier $NAME-final"
  echo "  aws ec2 delete-security-group --region $REGION --group-name $NAME-db"
  exit 1
fi

DIST=$(aws cloudfront list-distributions --query "DistributionList.Items[?Comment=='$NAME'].Id | [0]" --output text)
if [ -n "$DIST" ] && [ "$DIST" != None ]; then
  ETAG=$(aws cloudfront get-distribution-config --id "$DIST" --query ETag --output text)
  aws cloudfront get-distribution-config --id "$DIST" --query DistributionConfig > /tmp/$NAME-cf.json
  sed -i 's/"Enabled": true/"Enabled": false/' /tmp/$NAME-cf.json
  aws cloudfront update-distribution --id "$DIST" --if-match "$ETAG" --distribution-config "file://$(command -v cygpath >/dev/null && cygpath -m /tmp || echo /tmp)/$NAME-cf.json" >/dev/null
  echo "Disabling CloudFront $DIST (takes up to 15 minutes)"
  aws cloudfront wait distribution-deployed --id "$DIST"
  aws cloudfront delete-distribution --id "$DIST" --if-match "$(aws cloudfront get-distribution-config --id "$DIST" --query ETag --output text)"
fi

IID=$(aws ec2 describe-instances --filters Name=tag:app,Values="$NAME" Name=instance-state-name,Values=pending,running,stopped \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
if [ "$IID" != None ]; then
  VOL=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].BlockDeviceMappings[0].Ebs.VolumeId' --output text)
  aws ec2 terminate-instances --instance-ids "$IID" >/dev/null && aws ec2 wait instance-terminated --instance-ids "$IID"
  if [ "${DELETE_DATA:-no}" = yes ]; then aws ec2 delete-volume --volume-id "$VOL"; echo "Deleted data volume $VOL"
  else echo "Kept data volume $VOL (delete it with: aws ec2 delete-volume --volume-id $VOL --region $REGION)"; fi
fi
# Elastic IP (tagged app=$NAME): billed while unattached, so release it.
for A in $(aws ec2 describe-addresses --filters Name=tag:app,Values="$NAME" --query "Addresses[].AllocationId" --output text); do
  aws ec2 release-address --allocation-id "$A" && echo "Released Elastic IP $A"; done

SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values="$NAME-web" --query 'SecurityGroups[0].GroupId' --output text)
[ "$SG" != None ] && aws ec2 delete-security-group --group-id "$SG"
ROLE=$NAME-ec2
if aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam remove-role-from-instance-profile --instance-profile-name "$ROLE" --role-name "$ROLE" || true
  aws iam delete-instance-profile --instance-profile-name "$ROLE" || true
  aws iam detach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore || true
  aws iam delete-role-policy --role-name "$ROLE" --policy-name "$NAME-app" || true
  aws iam delete-role --role-name "$ROLE"
fi
aws s3 rb "s3://$BUCKET" --force 2>/dev/null || true
echo "Kept the backups in s3://$NAME-backups-$ACCOUNT-$REGION (they expire on their own)."
echo "Done. SSM parameters under /$NAME/ were kept (encryption key); delete them when the data is gone."
