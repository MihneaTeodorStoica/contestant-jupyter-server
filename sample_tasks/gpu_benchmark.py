import torch
import subprocess

# Check if CUDA is available
print("PyTorch version:", torch.__version__)
print("CUDA available:", torch.cuda.is_available())
print("CUDA version:", torch.version.cuda)
print()

# Show GPU information
if torch.cuda.is_available():
    print("Number of GPUs:", torch.cuda.device_count())
    print("Current GPU:", torch.cuda.current_device())
    print("GPU Name:", torch.cuda.get_device_name(0))
    print("GPU Memory:", torch.cuda.get_device_properties(0).total_memory / 1e9, "GB")
    print()
    
    # Test tensor operations on GPU
    print("Creating tensor on GPU...")
    x = torch.randn(1000, 1000).cuda()
    y = torch.randn(1000, 1000).cuda()
    
    print("Running matrix multiplication on GPU...")
    z = torch.matmul(x, y)
    
    print("Success! GPU computation works.")
    print("Result shape:", z.shape)
    print("Result device:", z.device)
    print()
    
    # Quick benchmark
    import time
    
    # GPU benchmark
    x_gpu = torch.randn(5000, 5000).cuda()
    start = time.time()
    for _ in range(100):
        _ = torch.matmul(x_gpu, x_gpu)
    torch.cuda.synchronize()
    gpu_time = time.time() - start
    
    # CPU benchmark
    x_cpu = torch.randn(5000, 5000)
    start = time.time()
    for _ in range(100):
        _ = torch.matmul(x_cpu, x_cpu)
    cpu_time = time.time() - start
    
    print(f"GPU Time: {gpu_time:.4f}s")
    print(f"CPU Time: {cpu_time:.4f}s")
    print(f"GPU Speedup: {cpu_time/gpu_time:.2f}x")
else:
    print("CUDA is not available. GPU not detected.")
    print("\nRunning nvidia-smi to check GPU:")
    try:
        result = subprocess.run(['nvidia-smi'], capture_output=True, text=True)
        print(result.stdout)
    except Exception as e:
        print(f"Could not run nvidia-smi: {e}")
