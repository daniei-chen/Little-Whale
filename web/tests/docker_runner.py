"""Compose test-container entry point; all writes stay in its /tmp tmpfs."""
import subprocess
import sys


def run(*arguments):
    subprocess.run([sys.executable, *arguments], check=True)


def main():
    server = subprocess.Popen([
        sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
        "--port", "8000", "--no-access-log", "--no-proxy-headers",
    ])
    try:
        run("-m", "tests.container_check")
        run("-m", "pip", "install", "--user", "--no-cache-dir", "-r", "requirements-dev.txt")
        run("-m", "pip", "check")
        run("-m", "pytest", "-q", "-p", "no:cacheprovider")
        run("-m", "tests.browser_smoke", "--screenshots", "/tmp/ui-check")
        print("All Docker verification checks passed", flush=True)
    finally:
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


if __name__ == "__main__":
    main()
