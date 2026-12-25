from getpass import getpass
from config import SecretStore, load_config
print(f"Register a Google Web client with redirect http://localhost:{load_config().port}/api/v2/auth/google/callback")
client=input("Web client ID: ").strip()
secret=getpass("Web client secret (hidden): ").strip()
if not client.endswith(".apps.googleusercontent.com") or not secret:
    raise SystemExit("Missing Google client settings")
if not SecretStore.set("google_web_secret",secret) or not SecretStore.set("google_web_id",client):
    raise SystemExit("Credential Manager write failed")
android=input("Optional Android client ID (leave empty to skip): ").strip()
if android and (not android.endswith(".apps.googleusercontent.com") or not SecretStore.set("google_android_id",android)):
    raise SystemExit("Android client ID could not be stored")
print("Open Security in the signed-in dashboard and select Link Google.")
