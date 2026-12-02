"""Rilevamento automatico dell'hardware per configurazione ottimale."""

import platform
import os
import subprocess
import shutil
from typing import Optional
from .models import HardwareProfile


def detect_hardware() -> HardwareProfile:
    """Rileva le caratteristiche hardware del sistema."""
    # Sistema operativo
    os_name = platform.system()
    
    # CPU cores
    cpu_cores = os.cpu_count() or 1
    
    # RAM totale in GB
    ram_gb = 0.0
    try:
        if os_name == "Linux":
            with open("/proc/meminfo", "r") as f:
                meminfo = f.read()
                # Cerca la riga MemTotal
                for line in meminfo.split('\n'):
                    if line.startswith('MemTotal:'):
                        total_kb = int(line.split()[1])
                        ram_gb = total_kb / (1024 * 1024)  # Converti da KB a GB
                        break
        else:
            # Fallback per Mac/Windows
            ram_bytes = os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
            ram_gb = ram_bytes / (1024 ** 3)
    except Exception:
        # Fallback molto semplice
        ram_gb = 8.0  # Default ragionevole
    
    # GPU NVIDIA
    gpu_name = None
    vram_mb = 0
    
    try:
        # Prova a eseguire nvidia-smi con timeout
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3
        )
        if result.returncode == 0:
            output = result.stdout.strip()
            if output:
                lines = output.split('\n')
                first_line = lines[0]
                parts = first_line.split(', ')
                if len(parts) >= 2:
                    gpu_name = parts[0].strip()
                    vram_mb = int(parts[1].strip())
    except (subprocess.TimeoutExpired, FileNotFoundError):
        # nvidia-smi non disponibile o timeout
        pass
    
    # Rilevamento strumenti
    has_tesseract = shutil.which("tesseract") is not None
    has_pdftotext = shutil.which("pdftotext") is not None
    has_llama_server = shutil.which("llama-server") is not None
    has_ollama = shutil.which("ollama") is not None
    
    # Calcola configurazione consigliata
    recommended_provider: str
    recommended_local_model: str
    recommended_workers: int
    
    if vram_mb >= 16000:
        recommended_provider = "local"
        recommended_local_model = "qwen3-coder-30b"
        recommended_workers = 2
    elif vram_mb >= 7500:
        recommended_provider = "local"
        recommended_local_model = "qwen3-8b"
        recommended_workers = 1
    elif vram_mb >= 4000:
        recommended_provider = "local"
        recommended_local_model = "qwen3-4b"
        recommended_workers = 1
    else:
        recommended_provider = "gemini"
        recommended_local_model = "qwen3-4b"
        recommended_workers = 2
    
    return HardwareProfile(
        os_name=os_name,
        cpu_cores=cpu_cores,
        ram_gb=ram_gb,
        gpu_name=gpu_name,
        vram_mb=vram_mb,
        has_tesseract=has_tesseract,
        has_pdftotext=has_pdftotext,
        has_llama_server=has_llama_server,
        has_ollama=has_ollama,
        recommended_provider=recommended_provider,
        recommended_local_model=recommended_local_model,
        recommended_workers=recommended_workers
    )


def apply_hardware_defaults(overwrite: bool = False) -> HardwareProfile:
    """Rileva l'hardware e applica le impostazioni consigliate."""
    from .config import load_settings, save_user_settings
    
    # Carica le impostazioni attuali
    settings = load_settings()
    
    # Se il file di configurazione esiste e non vogliamo sovrascrivere, non fare nulla
    if not overwrite and settings.config_file.exists():
        return detect_hardware()
    
    # Rileva hardware
    profile = detect_hardware()
    
    # Salva le impostazioni consigliate
    save_user_settings({
        "llm_provider": profile.recommended_provider,
        "local_llm_model": profile.recommended_local_model,
        "max_workers": profile.recommended_workers
    }, config_path=settings.config_file)
    
    return profile


if __name__ == "__main__":
    profile = detect_hardware()
    print(profile.model_dump_json(indent=2))