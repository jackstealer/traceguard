#!/bin/bash
# EC2 first-boot script (Amazon Linux 2023). deploy.sh fills in __BUCKET__, __BACKUPS__, __REGION__ and __NAME__.
# Installs Docker, unpacks the TraceGuard bundle from S3, writes a production .env with fresh secrets,
# starts the stack and creates the first admin account locally, before the site is reachable from outside.
set -euo pipefail
exec > >(tee /var/log/traceguard-setup.log) 2>&1
BUCKET=__BUCKET__ BACKUPS=__BACKUPS__ REGION=__REGION__ NAME=__NAME__ APP=/opt/traceguard

# 2 GB swap: image builds on a small instance otherwise run out of memory.
if [ ! -f /swapfile ]; then fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab; fi

dnf install -y docker python3 tar gzip
systemctl enable --now docker
P=/usr/libexec/docker/cli-plugins; mkdir -p $P
curl -fsSL -o $P/docker-compose https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64
BX=$(curl -fsSL https://api.github.com/repos/docker/buildx/releases/latest | python3 -c "import sys,json; print(json.load(sys.stdin)['tag_name'])")
curl -fsSL -o $P/docker-buildx "https://github.com/docker/buildx/releases/download/$BX/buildx-$BX.linux-amd64"
chmod +x $P/docker-compose $P/docker-buildx

# Fetch and unpack the bundle; deploy.sh runs this again (through SSM) to ship new code.
cat > /usr/local/bin/traceguard-fetch <<FETCH
#!/bin/bash
set -euo pipefail
mkdir -p $APP && cd $APP
aws s3 cp "s3://$BUCKET/traceguard.tgz" /tmp/traceguard.tgz --region "$REGION"
tar -xzf /tmp/traceguard.tgz -C $APP
# The security group only admits CloudFront, so nginx may trust X-Forwarded-For from any address;
# otherwise every user would share one CloudFront IP for rate limiting.
sed -i 's|set_real_ip_from 127.0.0.1;|set_real_ip_from 127.0.0.1;\\n    set_real_ip_from 0.0.0.0/0;|' frontend/nginx.conf
FETCH
chmod +x /usr/local/bin/traceguard-fetch
traceguard-fetch
cd $APP

if [ ! -f .env ]; then
  rnd() { python3 -c "import secrets; print(secrets.token_urlsafe($1))"; }
  FERNET=$(python3 -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())")
  cp .env.example .env
  set_env() { grep -q "^$1=" .env && sed -i "s|^$1=.*|$1=$2|" .env || echo "$1=$2" >> .env; }
  set_env POSTGRES_PASSWORD "$(rnd 32)"
  set_env JWT_SECRET "$(rnd 48)"
  set_env DATA_ENCRYPTION_KEYS "$FERNET"
  set_env ENVIRONMENT production
  set_env FRONTEND_BIND 0.0.0.0
  set_env CORS_ORIGINS '[]'
  set_env BACKEND_MEM_LIMIT 1g
  set_env WEB_CONCURRENCY 2
  chmod 600 .env
  # Without this key the encrypted columns cannot be read: keep a copy outside the instance.
  aws ssm put-parameter --region "$REGION" --name "/$NAME/data-encryption-key" --type SecureString --value "$FERNET" --overwrite
fi

docker compose up -d --build
for i in $(seq 1 60); do curl -fs http://localhost:8080/api/health >/dev/null && break; sleep 5; done

# First account becomes admin. Create it here so nobody on the internet can claim it first.
if curl -fs http://localhost:8080/api/auth/bootstrap-status | grep -q '"needs_setup":true'; then
  PW="$(python3 -c "import secrets; print(secrets.token_urlsafe(18))")A1!"
  curl -fs -X POST http://localhost:8080/api/auth/register -H 'content-type: application/json' \
    -d "{\"username\":\"admin\",\"password\":\"$PW\"}" >/dev/null
  aws ssm put-parameter --region "$REGION" --name "/$NAME/admin-password" --type SecureString --value "$PW" --overwrite
fi
bash backend/scripts/backup-s3.sh --install "$BACKUPS" "$REGION"
echo "TraceGuard setup finished"
