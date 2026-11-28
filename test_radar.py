import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import timedelta

import radar
import sources

class Checks(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(sources.dates("16 tot 25 juli 2027"),("2027-07-16","2027-07-25"))
        self.assertEqual(sources.dates("28 y 29 de mayo de 2027"),("2027-05-28","2027-05-29"))
        self.assertEqual(sources.dates("Nov 25, 2026 - Dic 30, 2026"),("2026-11-25","2026-12-30"))
    def test_deck(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(radar,"DATA",Path(tmp)):
            d=(radar.now().date()+timedelta(days=14)).isoformat()
            record=dict(title="Test festival",kind="event",region="east-flanders",start=d,url="https://example.org/event")
            with radar.db() as c:
                radar.action(c,"/api/add",record)
                radar.action(c,"/api/add",record)
                rows=radar.events(c)
                self.assertEqual(len(rows),1)
                radar.action(c,"/api/feedback",dict(id=rows[0]["id"],choice="save"))
            with radar.db() as c:
                self.assertEqual(radar.events(c)[0]["choice"],"save")
    def test_metadata(self):
        page=sources.Page('<meta property="og:image" content="/cover.jpg"><h1>Live</h1><p>A special daytime performance by the canals in Ghent.</p>')
        s=dict(id="s",name="Source",region="east-flanders")
        row=sources.enrich(sources.item(s,"Live","https://example.org/day"),page)
        self.assertEqual(row["image"],"https://example.org/cover.jpg")
        self.assertIn("performance",row["summary"])
    def test_installation_is_local(self):
        root=Path(__file__).parent
        for filename in ("install.sh","compose.yaml"):
            text=(root/filename).read_text()
            for old in ("/opt/event-radar","/etc/event-radar","/var/lib/event-radar"):
                self.assertNotIn(old,text)
