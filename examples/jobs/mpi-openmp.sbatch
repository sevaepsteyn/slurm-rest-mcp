#!/bin/bash
#SBATCH --job-name=hybrid
#SBATCH --time=00:30:00
#SBATCH --nodes=2
#SBATCH --ntasks-per-node=4
#SBATCH --cpus-per-task=2
#SBATCH --output=hybrid-%j.out

# 2 nodes x 4 MPI ranks, 2 OpenMP threads per rank. Binding flags go on srun, not #SBATCH.
export OMP_NUM_THREADS=$SLURM_CPUS_PER_TASK
export OMP_PLACES=threads OMP_PROC_BIND=spread
srun --cpu-bind=cores ./my_mpi_app input.dat
