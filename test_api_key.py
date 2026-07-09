import os
import sys

import requests
from dotenv import load_dotenv


def main():
    load_dotenv()

    api_key = os.getenv("COMPOSIO_API_KEY")
    if not api_key:
        print("COMPOSIO_API_KEY not found in environment/.env")
        sys.exit(1)

    response = requests.get(
        "https://backend.composio.dev/api/v3/auth_configs",
        headers={"x-api-key": api_key},
        timeout=30,
    )

    if response.status_code == 200:
        print("API key is valid.")
    elif response.status_code in (401, 403):
        print(f"Invalid API key: HTTP {response.status_code}")
        sys.exit(1)
    else:
        print(f"Unexpected response: HTTP {response.status_code} - {response.text}")
        sys.exit(1)


if __name__ == "__main__":
    main()
