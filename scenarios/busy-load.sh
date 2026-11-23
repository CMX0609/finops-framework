#!/bin/bash
# EC2 user data for the "busy" test instance (M2 negative case, later S1n).
# Keeps CPUUtilization at roughly 9% on a 2-vCPU t3.micro: one process spins
# for 0.18 s of every second (18% of one vCPU = 9% of the instance), which is
# above the 5% CpuThreshold and below the t3.micro baseline of 10% per vCPU,
# so standard CPU credits are not drained. Needs no network or packages
# (the instance has no public IP).
cat > /usr/local/bin/finops-load.sh <<'EOS'
#!/bin/bash
while true; do
  timeout 0.18 sh -c 'while :; do :; done'
  sleep 0.82
done
EOS
chmod +x /usr/local/bin/finops-load.sh
systemd-run --unit=finops-load --description="finops-framework test CPU load" /usr/local/bin/finops-load.sh
