"""Synthetic receipts and images; no real vehicle or customer data."""
import datetime as dt
import http.client
import json
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import zlib

from maintenance_ocr import PNG, inspect_image, draft_from_text, MAX_IMAGE_BYTES
from server import Store, Handler

RECEIPT = """EXAMPLE AUTO
Invoice # A-123
Invoice Date: 12/05/2026
Due Date: 12/31/2026
Odometer In: 61,240
Odometer Out: 61,245
Engine oil & filter replaced
Full synthetic 0W-40 oil 7 quarts
Oil filter
Recommended spark plugs declined
Parts Total $84.00
Labor Total $65.00
Tax $12.33
Grand Total $161.33
Balance Due $0.00
customer@email.invalid"""


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width=1, height=1):
    hdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return PNG + chunk(b"IHDR", hdr) + chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff")) + chunk(b"IEND", b"")


class ParserTests(unittest.TestCase):
    def test_cautious_draft(self):
        draft, warnings = draft_from_text(RECEIPT, dt.date(2026,12,17))
        self.assertEqual(draft["service"], "Engine oil & filter")
        self.assertEqual(draft["date"], "2026-12-05")
        self.assertEqual(draft["odometer"], 61245)
        self.assertEqual(draft["cost"], 161.33)
        self.assertIn("Engine oil & filter replaced", draft["details"])
        self.assertNotIn("declined", draft["details"])
        self.assertNotIn("@", draft["details"])
        self.assertNotIn("Parts Total", draft["details"])
        self.assertFalse(warnings)
    def test_missing_and_ambiguous(self):
        draft, warnings=draft_from_text("Invoice Date: 12/01/2026\nInvoice Date: 12/03/2026\n"
                                        "Total: $300.00\nTotal: $350.00\n"
                                        "Mileage: 50,000 KM\nRecommended spark plugs declined",
                                        dt.date(2026,12,17))
        self.assertEqual(draft["date"], "")
        self.assertIsNone(draft["odometer"])
        self.assertIsNone(draft["cost"])
        self.assertEqual(draft["service"], "")
        self.assertGreaterEqual(len(warnings), 4)
    def test_valid_png_and_rejected_invalid(self):
        self.assertEqual(inspect_image(png(), "image/png"), (".png","image/png",1,1))
        for value in [b"<svg></svg>", PNG, png() + b"evil", png()[:-1], png(10001), b"x"*(MAX_IMAGE_BYTES+1)]:
            with self.subTest(length=len(value)):
                with self.assertRaises(ValueError):inspect_image(value)
        with self.assertRaises(ValueError):inspect_image(png(),"image/jpeg")


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.s=Store(self.temp.name)
        self.stub=patch("server.run_ocr",return_value=(RECEIPT, []))
        self.stub.start()
        self.addCleanup(self.stub.stop)
    def tearDown(self):self.temp.cleanup()
    def upload(self):
        return self.s.upload_maintenance_image(png(),"receipt.png","image/png")
    def test_attach_save_delete_restrict(self):
        first=self.upload(); second=self.upload()
        self.assertNotEqual(first["attachment_id"],second["attachment_id"])
        self.assertEqual(first["draft"]["service"],"Engine oil & filter")
        self.assertEqual(self.s.maintenance()["records"],[])
        self.assertEqual(len(list(self.s.maintenance_images.glob("*.png"))),1)
        saved=self.s.add_maintenance({"date":"2026-12-05","service":"Engine oil & filter",
                      "attachment_ids":[first["attachment_id"]]})
        self.assertEqual(saved["attachments"][0]["filename"],"receipt.png")
        self.assertEqual(saved["attachments"][0]["id"],first["attachment_id"])
        self.assertEqual(self.s.delete_pending_attachment(first["attachment_id"]),409)
        self.assertEqual(self.s.delete_pending_attachment(second["attachment_id"]),200)
        self.assertEqual(self.s.attachment(first["attachment_id"])[0],png())
        self.assertTrue(self.s.remove_maintenance(saved["id"]))
        self.assertEqual(self.s.delete_pending_attachment(first["attachment_id"]),409)
        self.assertEqual(self.s.attachment(first["attachment_id"])[0],png())
    def test_pending_cancel_removes_unused_image(self):
        first=self.upload()
        self.assertEqual(self.s.delete_pending_attachment(first["attachment_id"]),200)
        self.assertEqual(self.s.delete_pending_attachment(first["attachment_id"]),404)
        self.assertIsNone(self.s.attachment(first["attachment_id"]))
        self.assertFalse(list(self.s.maintenance_images.iterdir()))
    def test_transaction_and_invalid_inputs(self):
        first=self.upload()["attachment_id"]
        base={"date":"2026-12-05","service":"Oil change"}
        for ids in ([first,9999],[first,first],[str(first)],[True],list(range(1,12)),"bad"):
            with self.subTest(ids=ids):
                with self.assertRaises(ValueError):self.s.add_maintenance({**base,"attachment_ids":ids})
        self.assertEqual(self.s.maintenance()["records"],[])
        with self.assertRaises(ValueError):self.s.upload_maintenance_image(png(),"bad.jpg","image/png")
        saved=self.s.add_maintenance({**base,"attachment_ids":[first]})
        with self.assertRaises(ValueError):self.s.add_maintenance({**base,"attachment_ids":[first]})
        self.assertEqual(len(self.s.maintenance()["records"]),1)
        self.assertTrue(saved["attachments"])
    def test_about(self):
        self.assertEqual(self.s.about()["status"], "unavailable")
        p=Path(self.temp.name)/"about_vehicle_public.json"
        p.write_text(json.dumps({"status":"ready","facts":[{"label":"Model","value":"SQ5"}]}))
        self.assertEqual(self.s.about()["facts"][0]["value"],"SQ5")
        p.write_bytes(b"a"*(1024*1024+1))
        self.assertEqual(self.s.about()["status"],"unavailable")


class HTTPAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.s=Store(self.temp.name)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.server.store=self.s
        self.port=self.server.server_address[1]
        self.host=f"127.0.0.1:{self.port}"
        self.proxy="private.example.ts.net"
        self.server.allowed_hosts={self.host,self.proxy}
        self.server.tailnet_hosts={self.proxy}
        self.server.tailnet_user="owner@example.com"
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.stub=patch("server.run_ocr",return_value=(RECEIPT,[]))
        self.stub.start();self.addCleanup(self.stub.stop)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.temp.cleanup()
    def call(self,method,path,headers=None,body=None):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            c.request(method,path,body=body,headers=headers or {})
            r=c.getresponse();return r.status,dict(r.getheaders()),r.read()
        finally:c.close()
    def test_authenticated_image_endpoints(self):
        url="/api/maintenance/ocr?name=receipt.png"
        image={"Content-Type":"image/png"}
        self.assertEqual(self.call("POST",url,{**image,"Origin":"https://evil.com"},png())[0],403)
        self.assertEqual(self.call("POST",url,{**image,"Host":self.proxy},png())[0],403)
        self.assertEqual(self.call("POST",url,{**image,"Sec-Fetch-Site":"cross-site"},png())[0],403)
        self.assertEqual(self.call("POST",url,image,b"not image")[0],400)
        status,_,raw=self.call("POST",url,image,png())
        self.assertEqual(status,201)
        aid=json.loads(raw)["attachment_id"]
        image_path=f"/api/maintenance/attachments/{aid}"
        status,headers,body=self.call("GET",image_path)
        self.assertEqual(status,200)
        self.assertEqual(headers["Content-Type"],"image/png")
        self.assertEqual(headers["X-Content-Type-Options"],"nosniff")
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertEqual(body,png())
        self.assertEqual(self.call("GET",image_path,{"Host":"evil.com"})[0],403)
        self.assertEqual(self.call("GET",image_path,{"Sec-Fetch-Site":"cross-site"})[0],403)
        self.assertEqual(self.call("DELETE",image_path)[0],200)
        self.assertEqual(self.call("GET",image_path)[0],404)
        self.assertEqual(self.call("GET","/api/about",{"Host":self.proxy})[0],403)
        self.assertEqual(self.call("GET","/api/about")[0],200)

if __name__=="__main__":unittest.main()
