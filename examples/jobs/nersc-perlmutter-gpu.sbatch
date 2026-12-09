#!/bin/bash
#SBATCH --job-name=train
#SBATCH --account=m0000
#SBATCH --constraint=gpu
#SBATCH --qos=regular
#SBATCH --time=01:00:00
#SBATCH --nodes=2
#SBATCH --ntasks-per-node=4
#SBATCH --cpus-per-task=32
#SBATCH --gpus-per-node=4
#SBATCH --output=train-%j.out

# Perlmutter GPU nodes: 4 A100s and 64 cores (128 hardware threads) each. One task per GPU,
# -c 32 = 2 x floor(64 / 4) per NERSC's rule. Replace m0000 with your project.
# Check with SLURM_MCP_SITE=nersc: slurm_batch_script_draft / slurm_job_submit warn on policy mistakes.
export SLURM_CPU_BIND=cores
srun --gpus-per-task=1 --gpu-bind=none python train.py
