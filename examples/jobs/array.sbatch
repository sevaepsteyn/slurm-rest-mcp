#!/bin/bash
#SBATCH --job-name=sweep
#SBATCH --time=00:10:00
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem-per-cpu=1G
#SBATCH --array=1-20%4
#SBATCH --output=sweep-%A_%a.out

# 20 independent tasks, at most 4 running at once. Each gets its own SLURM_ARRAY_TASK_ID.
echo "task $SLURM_ARRAY_TASK_ID of array $SLURM_ARRAY_JOB_ID"
python3 -c "import sys; n=int(sys.argv[1]); print(n, n*n)" "$SLURM_ARRAY_TASK_ID"
