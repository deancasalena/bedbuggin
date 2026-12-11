"""Reading a listing link: the pure parts (no network)."""

from bedbuggin import listing


def test_address_from_the_link_itself():
    assert listing.from_slug("https://www.zillow.com/homedetails/640-Eddy-St-APT-5-San-Francisco-CA-94109/2068_zpid/") == "640 Eddy St, San Francisco, CA 94109"
    assert listing.from_slug("https://www.apartments.com/1450-franklin-st-san-francisco-ca/abc123/") == "1450 Franklin St, San Francisco, CA"
    assert listing.from_slug("https://www.redfin.com/CA/San-Francisco/950-Pine-St-94108/unit-4/home/1") == "950 Pine St, San Francisco, CA 94108"
    assert listing.from_slug("https://example.com/listings/12345") is None


def test_page_with_structured_data():
    page = """<html><head><title>$2,300 / studio - Sunny studio near Civic Center</title>
    <script type="application/ld+json">{"@type": "Apartment", "numberOfBedrooms": 0, "numberOfBathroomsTotal": 1,
      "address": {"streetAddress": "640 Eddy St", "addressLocality": "San Francisco", "addressRegion": "CA", "postalCode": "94109"}}</script>
    </head><body><span class="price">$2,300</span></body></html>"""
    assert listing.parse(page) == {"address": "640 Eddy St, San Francisco, CA 94109", "bedrooms": 0.0, "bathrooms": 1.0, "asking_rent": 2300.0}


def test_page_with_only_text():
    got = listing.parse("<title>1 bed, 1.5 bath apartment for $3,400/mo</title><p>Located at 1450 Franklin St, San Francisco, CA 94109. Deposit $500.</p>")
    assert got == {"asking_rent": 3400.0, "bedrooms": 1.0, "bathrooms": 1.5, "address": "1450 Franklin St, San Francisco, CA 94109"}


def test_only_public_sites_are_fetched():
    for url in ("http://localhost:8787/api/health", "http://127.0.0.1/", "http://192.168.1.4/x", "file:///etc/hosts", "http://printer.local/"):
        assert listing.from_url(url)["found"] is False
