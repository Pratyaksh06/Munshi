package app.munshi;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class SmsFilterTest {
    @Test
    public void bankAlertsAreSent() {
        assertTrue(SmsFilter.shouldSend("VM-EXMPBK",
                "Sent Rs.250.00 From Example Bank A/C *1234 To ZOMATO On 15/10/26 Ref 612345678901"));
        assertTrue(SmsFilter.shouldSend("JD-SMPUPI-S",
                "Dear UPI user A/C X5678 debited by 250.0 on date 15Oct26 trf to SWIGGY Refno 612345678903"));
        assertTrue(SmsFilter.shouldSend("AD-NEWBNK",
                "INR 100.00 debited from A/c XX1111 via UPI. Ref 612345678912"));
    }

    @Test
    public void otpsNeverLeaveThePhone() {
        assertFalse(SmsFilter.shouldSend("VM-EXMPBK",
                "123456 is your OTP for txn of Rs.2,000.00 on Example Bank Card x4455. Do not share."));
        assertFalse(SmsFilter.shouldSend("VM-DEMOBK",
                "Your one-time password for Rs 500 on A/c XX1234 is 9988. Never share it."));
    }

    @Test
    public void personalAndShopMessagesStay() {
        assertFalse(SmsFilter.shouldSend("+919876543210", "Rs.5,000.00 credited to your A/c XX1234. Ref 612345678911"));
        assertFalse(SmsFilter.shouldSend("VM-SWIGGY", "Your order of Rs 250 is on the way"));
        assertFalse(SmsFilter.shouldSend("VM-EXMPBK", "Happy Diwali from Example Bank!"));
        assertFalse(SmsFilter.shouldSend(null, "Rs 5 A/c 1234"));
        assertFalse(SmsFilter.shouldSend("VM-EXMPBK", null));
    }

    @Test
    public void serverAddressMustBeHttps() {
        assertEquals("https://my-pc.tail1234.ts.net", Api.normaliseServer(" my-pc.tail1234.ts.net "));
        assertEquals("https://my-pc.tail1234.ts.net", Api.normaliseServer("https://My-PC.tail1234.ts.net/"));
        assertNull(Api.normaliseServer("http://my-pc.tail1234.ts.net"));
        assertNull(Api.normaliseServer("https://evil.example/phish"));
        assertNull(Api.normaliseServer("https://user@my-pc.ts.net"));
        assertNull(Api.normaliseServer(""));
    }

    @Test
    public void onlyTheLinkedServerOpensInsideTheApp() {
        String server = "https://my-pc.tail1234.ts.net";
        assertTrue(Api.sameOrigin(server, "https://my-pc.tail1234.ts.net/api/x?y=1"));
        assertTrue(Api.sameOrigin(server, "https://MY-PC.tail1234.ts.net"));
        assertFalse(Api.sameOrigin(server, "https://my-pc.tail1234.ts.net:8443/"));
        assertFalse(Api.sameOrigin(server, "http://my-pc.tail1234.ts.net/"));
        assertFalse(Api.sameOrigin(server, "https://my-pc.tail1234.ts.net.evil.example/"));
        assertFalse(Api.sameOrigin(server, "https://evil.example/my-pc.tail1234.ts.net"));
        assertFalse(Api.sameOrigin(server, "not a url"));
        // The server was saved with an explicit :443: pages without a port are the same service.
        assertTrue(Api.sameOrigin("https://my-pc.tail1234.ts.net:443", "https://my-pc.tail1234.ts.net/"));
        assertTrue(Api.sameOrigin("https://my-pc.tail1234.ts.net:8443", "https://my-pc.tail1234.ts.net:8443/a"));
    }

    /** The cases in sms_cases.tsv are also run against the server's rules (backend test_sms_parser). */
    @Test
    public void sharedCasesBehaveAsListed() throws Exception {
        int checked = 0;
        try (java.io.BufferedReader in = new java.io.BufferedReader(new java.io.InputStreamReader(
                getClass().getResourceAsStream("/sms_cases.tsv"), java.nio.charset.StandardCharsets.UTF_8))) {
            String line;
            while ((line = in.readLine()) != null) {
                if (line.isEmpty() || line.startsWith("#")) continue;
                String[] c = line.split("\\t", 3);
                assertEquals(line, 3, c.length);
                assertEquals(line, c[0].equals("send"), SmsFilter.shouldSend(c[1], c[2]));
                if (c[0].equals("otp")) assertTrue(line, SmsFilter.isOtp(c[2]));
                checked++;
            }
        }
        assertTrue(checked >= 8);
    }
}
