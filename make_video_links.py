
import argparse
import hashlib
import hmac
import os
import sys
from urllib.parse import urljoin

import psycopg2


def get_db_connection():
    required = (
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
    )

    missing = [name for name in required if not os.environ.get(name)]

    if missing:
        raise RuntimeError(
            "Missing environment variables: " + ", ".join(missing)
        )

    return psycopg2.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ["DB_PORT"]),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        connect_timeout=5,
    )


def generate_token(company_id, secret):
    message = str(company_id).encode("utf-8")
    key = secret.encode("utf-8")

    return hmac.new(
        key,
        message,
        hashlib.sha256,
    ).hexdigest()


def make_video_links(company_name=None, base_url=None, force=False):
    secret = os.environ.get("VIDEO_LINK_SECRET")

    if not secret:
        raise RuntimeError("VIDEO_LINK_SECRET is not configured")

    if not base_url:
        base_url = os.environ.get(
            "VIDEO_BASE_URL",
            "http://localhost:8000",
        )

    base_url = base_url.rstrip("/") + "/"

    conn = get_db_connection()
    generated = 0

    try:
        with conn.cursor() as cursor:
            query = """
                SELECT c.id, c.company_name
                FROM companies c
                JOIN videos v
                    ON v.company_name = c.company_name
                WHERE (%s IS NULL OR c.company_name = %s)
            """

            params = [company_name, company_name]

            if not force:
                query += " AND c.link_token IS NULL"

            query += " ORDER BY c.id"

            cursor.execute(query, params)
            companies = cursor.fetchall()

            for company_id, name in companies:
                token = generate_token(company_id, secret)

                cursor.execute(
                    """
                    UPDATE companies
                    SET link_token = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (token, company_id),
                )

                link = urljoin(
                    base_url,
                    "watch?id=" + token,
                )

                print(f"{name}: {link}")
                generated += 1

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

    print()
    print(f"Generated links: {generated}")


def main():
    parser = argparse.ArgumentParser(
        description="Generate shareable video links"
    )

    parser.add_argument(
        "--company",
        help="Generate a link for one company",
    )

    parser.add_argument(
        "--base-url",
        help="Public base URL of the video service",
    )

    parser.add_argument(
        "--force",
        action="store_true",
        help="Regenerate existing tokens",
    )

    args = parser.parse_args()

    try:
        make_video_links(
            company_name=args.company,
            base_url=args.base_url,
            force=args.force,
        )
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
