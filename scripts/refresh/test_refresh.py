"""Representative positive and negative tests for the chart refresh."""
import unittest

from printed_identity import verify_printed
from update import source_url, decoder, FORECAST_DECODERS


def source(name):
    return {"name":name,"last_modified":"Fri, 25 Dec 2026 03:37:00 GMT"}


class PrintedIdentityTests(unittest.TestCase):
    def test_native_observation_only_uses_printed_reference(self):
        product={"code":"AUPQ35","id":"aupq35"}
        self.assertEqual(verify_printed(product,source("aupq35_00.pdf"),
                                       (["AUPQ35 250000UTC DEC 2026"],[])).isoformat(),"2026-12-25T00:00:00+00:00")
        for text in ("AUPQ78 250000UTC DEC 2026","AUPQ35","AUPQ35 251200UTC DEC 2026"):
            with self.assertRaises(ValueError):
                verify_printed(product,source("aupq35_00.pdf"),([text],[]))

    def test_forecast_panels_reject_swapped_hours_or_dates(self):
        product={"code":"FXFE502","id":"fxfe502"}
        title=["FXFE502 250000UTC DEC 2026"]
        panel=["T=12 500hPa VALID 251200UTC","T = 24 500hPa VALID 260000UTC"]*2
        self.assertEqual(verify_printed(product,source("fxfe502_00.pdf"),(title,panel)).day,25)
        for invalid in [panel[1:]+panel[:1],panel[:-1],panel[:-1]+["T=24 VALID 270000UTC"]]:
            with self.assertRaises(ValueError):
                verify_printed(product,source("fxfe502_00.pdf"),(title,invalid))

    def test_printed_identity_can_be_read_from_separate_lines(self):
        plate={"code":"AUPA25","id":"aupa25"}
        self.assertEqual(verify_printed(plate,source("aupa25_00.pdf"),
                                       (["AUPA25","250000Z DEC 2026"],[])).day,25)
        with self.assertRaises(ValueError):
            verify_printed(plate,source("aupa25_00.pdf"),(["AUPA25","240000Z","DEC 2026"],[]))

    def test_feas_printed_validity_and_monthly_sheet(self):
        product={"code":"FEAS02/FEAS502","id":"feas02-feas502"}
        initial=["FEASO2 241200Z DEC 2026"]
        valid=["FEAS502 241200Z DEC 2026\n( VALID 251200Z DEC 2026 )"]*2
        self.assertEqual(verify_printed(product,source("feas502_12.pdf"),(initial+valid,valid)).day,24)
        monthly={"code":"FCVX24","id":"fcvx24"}
        self.assertEqual(verify_printed(monthly,source("fcvx24_12.png"),
                                         (["2 週間気温予報資料（4） 初期値 2026.12.24.12 UTC"],[])).hour,12)
        with self.assertRaises(ValueError):
            verify_printed(monthly,source("fcvx24_12.png"),(["2週間気温予報資料（1）2026.12.24.12 UTC"],[]))

    def test_source_addresses_and_portable_decoders(self):
        self.assertEqual(source_url("https://www.jma.go.jp/bosai/numericmap/data/nwpmap/aupq35_00.pdf"),"aupq35_00.pdf")
        with self.assertRaises(ValueError):
            source_url("https://www.jma.go.jp/bosai/numericmap/data/nwpmap/aupq35_00.pdf?extra")
        for name in set(FORECAST_DECODERS.values()):
            self.assertTrue(callable(decoder(name)))


if __name__=="__main__":
    unittest.main()
