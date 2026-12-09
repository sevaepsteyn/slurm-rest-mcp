#!/bin/bash
#SBATCH --job-name=postprocess
#SBATCH --time=00:15:00
#SBATCH --ntasks=1
#SBATCH --dependency=afterok:12345
#SBATCH --output=post-%j.out

# Starts only after job 12345 completes successfully (exit code 0). Replace the job id.
./postprocess results/
