package app.munshi;

import java.util.Locale;
import java.util.regex.Pattern;

/**
 * Decides, on the phone, which SMS may leave it: bank transaction alerts only.
 *
 * <p>A message is sent to your Munshi server only if it comes from a registered (DLT) bank
 * sender header such as "VM-EXMPBK", mentions an amount and an account/card/UPI, and is not a
 * one-time password. Personal messages (from phone numbers) and OTPs never leave the phone. The
 * server checks all of this again.
 */
public final class SmsFilter {
    private SmsFilter() {}

    // Two-letter prefix, six-character entity code, optional -S/-T/-P/-G suffix.
    private static final Pattern HEADER =
            Pattern.compile("^[A-Z]{2}-([A-Z0-9]{6})(?:-[A-Z])?$", Pattern.CASE_INSENSITIVE);

    // An account number with its first digits hidden, as banks write it (as on the server).
    private static final Pattern MASKED_ACCOUNT = Pattern.compile(
            "\\b(?:a/c|acct|account|ac)\\.?\\s*(?:no\\.?|number)?\\s*[:\\-]?\\s*"
                    + "(?:ending\\s*(?:with|in)?\\s*)?\\(?[x*]+[x*.\\s\\-]*\\d{3,6}\\b",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern SAYS_BANK = Pattern.compile("\\bbank\\b", Pattern.CASE_INSENSITIVE);

    private static final Pattern OTP = Pattern.compile(
            "\\bOTP\\b|one[\\s-]?time[\\s-]?pass(?:word|code)|verification code|security code"
                    + "|\\bis your (?:\\w+ )?code\\b|do not share (?:this|it|the code)|never share",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern AMOUNT = Pattern.compile(
            "(?:rs\\.?|inr|₹)\\s*\\d|(?:debited|credited)\\s+(?:by|with|for)?\\s*\\d",
            Pattern.CASE_INSENSITIVE);

    private static final Pattern ANCHOR = Pattern.compile(
            "\\b(?:a/c|acct|account|ac|card|upi|vpa|ref|rrn|utr|imps|neft|rtgs|nach)\\b",
            Pattern.CASE_INSENSITIVE);

    /** Whether the sender is a bank's registered alert header (never a phone number). */
    public static boolean isBankSender(String sender, String body) {
        if (sender == null) return false;
        java.util.regex.Matcher m = HEADER.matcher(sender.trim());
        if (!m.matches()) return false;
        String code = m.group(1).toUpperCase(Locale.ROOT);
        return code.contains("BK") || code.contains("BNK") || code.contains("BANK")
                || (body != null && (SAYS_BANK.matcher(body).find() || MASKED_ACCOUNT.matcher(body).find()));
    }

    public static boolean isOtp(String body) {
        return body != null && OTP.matcher(body).find();
    }

    /** True for a message that may be sent to the server. */
    public static boolean shouldSend(String sender, String body) {
        if (body == null || body.isEmpty() || body.length() > 2000) return false;
        if (!isBankSender(sender, body)) return false;
        if (isOtp(body)) return false;
        return AMOUNT.matcher(body).find() && ANCHOR.matcher(body).find();
    }
}
