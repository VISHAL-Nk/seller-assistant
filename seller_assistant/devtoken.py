"""Print a token for local testing with curl.

    python -m seller_assistant.devtoken --role seller --sub <userId> --seller-id <sellerProfileId>
"""
import argparse

from .auth import mint_token
from .config import get_settings


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--role", choices=["seller", "admin"], default="seller")
    p.add_argument("--sub", required=True)
    p.add_argument("--seller-id")
    p.add_argument("--ttl", type=int, default=3600)
    a = p.parse_args()
    s = get_settings()
    if not s.seller_assistant_jwt_secret:
        raise SystemExit("SELLER_ASSISTANT_JWT_SECRET is not set")
    print(mint_token(sub=a.sub, role=a.role, seller_id=a.seller_id, ttl_seconds=a.ttl,
                     secret=s.seller_assistant_jwt_secret, issuer=s.seller_assistant_jwt_issuer,
                     audience=s.seller_assistant_jwt_audience))


if __name__ == "__main__":
    main()
