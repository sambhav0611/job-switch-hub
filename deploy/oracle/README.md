# Oracle Always Free VM setup

1. Sign up at cloud.oracle.com (card is for verification only; keep to Always Free shapes).
   Pick your **home region** carefully, it cannot be changed.
2. Compute -> Create instance: Ubuntu 22.04/24.04, shape **VM.Standard.A1.Flex (2 OCPU, 12 GB)**;
   if "out of host capacity", retry later or use **VM.Standard.E2.1.Micro**. Add your SSH public key,
   assign a public IPv4. No inbound ports are needed (workers only make outbound calls).
3. `ssh ubuntu@<ip>`, then:
   ```bash
   git clone https://github.com/<you>/job-switch-hub.git && cd job-switch-hub
   sudo -E bash deploy/oracle/setup.sh
   sudo nano /etc/jobhub.env
   ```
4. Upgrade to Pay As You Go (still free within limits) and set a $1 budget alert for extra safety
   against reclamation.
5. Verify after a day: `.venv/bin/python -m worker.jobhub.ops.metrics report`.
   Also compare with OCI Console -> Compute -> instance -> Metrics (CpuUtilization): that
   is the number Oracle uses. On the 1/8-OCPU Micro shape it can read differently from the in-VM figure.
