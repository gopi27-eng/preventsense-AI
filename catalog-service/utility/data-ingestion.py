import os
import time
import httpx
import psycopg2
from dotenv import load_dotenv

load_dotenv()

DB_CONFIG = {
    "dbname": os.getenv("POSTGRES_DB"),
    "user": os.getenv("POSTGRES_USER"),
    "password": os.getenv("POSTGRES_PASSWORD"),
    "host": "localhost",
    "port": 5433,
}

HEADERS = {
    "User-Agent": "PreventSenseAI-Dev/1.0 (local-dev@preventsense.app)"
}

def fetch_hospitals(query: str = "hospital in Yelahanka, Bengaluru", limit: int = 15):
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": query,
        "format": "json",
        "addressdetails": 1,
        "limit": limit,
    }
    with httpx.Client(headers=HEADERS, timeout=15.0) as client:
        response = client.get(url, params=params)
        response.raise_for_status()
        return response.json()

def save_to_postgres(hospitals: list[dict]):
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor()

    # Enable PostGIS extension if not already enabled
    cur.execute("CREATE EXTENSION IF NOT EXISTS postgis;")

    inserted = 0
    for item in hospitals:
        name = item.get("name") or item.get("display_name", "").split(",")[0]
        address = item.get("display_name", "")
        addr_details = item.get("address", {})
        city = addr_details.get("city") or addr_details.get("state_district") or "Bengaluru"
        area = addr_details.get("suburb") or addr_details.get("neighbourhood") or "Yelahanka"
        lat = float(item["lat"])
        lon = float(item["lon"])

        # Insert into facilities and skip duplicates with same name + coordinates
        cur.execute("""
            INSERT INTO facilities (
                name, facility_type, specialty, city, area,
                address, phone, rating, latitude, longitude, location, search_count
            )
            SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                   ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, 0
            WHERE NOT EXISTS (
                SELECT 1 FROM facilities
                WHERE name = %s AND latitude = %s AND longitude = %s
            );
        """, (
            name,
            "hospital",
            "General",
            city,
            area,
            address,
            "",
            0.0,
            lat,
            lon,
            lon,
            lat,
            name,
            lat,
            lon,
        ))
        inserted += cur.rowcount

    conn.commit()
    cur.close()
    conn.close()
    print(f"Done. Inserted {inserted} new hospitals into 'facilities' (out of {len(hospitals)} fetched).")

if __name__ == "__main__":
    print("Fetching hospitals from Nominatim...")
    data = fetch_hospitals()
    time.sleep(1)  # Respect Nominatim's 1 request/second rate limit
    if data:
        save_to_postgres(data)
    else:
        print("No hospitals returned. Try broadening the query string.")
