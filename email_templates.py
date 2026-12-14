"""First Milk email renderer: Python standard library only, with no network I/O.

Render HTML and plain text for an existing mail provider. Rendering never sends
mail, issues an OTP, changes authentication, schedules delivery, or creates an
unsubscribe endpoint. Callers must supply accurate event data and working URLs.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from urllib.parse import urlsplit


ALLOWED_HOSTS = frozenset({
    "firstmilkventure.com",
    "www.firstmilkventure.com",
    "admin.firstmilkventure.com",
    "delivery.firstmilkventure.com",
    "backend.firstmilkventure.com",
})

# Email clients may strip the stylesheet. Render the brand colours inline,
# then enhance the spacing and the reading surface where media queries work.
_MIDNIGHT = "#0B3048"
_DEEP = "#061B29"
_PEARL = "#F2F0E9"
_LIME = "#B9F12F"
_PAPER = "#FFFEFA"
_MUTED = "#465E6B"
_SOFT = "#C2D0D6"
_LINE = "#BDC5C4"
_DARK_LINE = "#446073"
_SURFACE = "#0D293B"
_WRAP = "overflow-wrap:anywhere;word-wrap:break-word;word-break:break-word;"
_TABLE = 'role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%"'
_CUSTOM_CSS = f"""
:root {{color-scheme:light dark;supported-color-schemes:light dark}}
body,table,td {{-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%}}
table {{mso-table-lspace:0pt;mso-table-rspace:0pt}}
a[x-apple-data-detectors],.detail-value a {{color:inherit!important;text-decoration:none!important}}
@media screen and (max-width:620px) {{
  .outer-pad {{padding:10px 6px!important}}
  .brand-pad,.content-pad,.footer-pad {{padding:20px 18px!important}}
  .email-title {{font-size:28px!important;line-height:34px!important}}
  .summary-pad,.ad-pad {{padding:16px!important}}
  .brand-icon {{width:52px!important;height:52px!important}}
  .brand-name {{font-size:22px!important;line-height:26px!important}}
}}
@media screen and (max-width:350px) {{
  .outer-pad {{padding:6px 2px!important}}
  .content-pad,.brand-pad,.footer-pad {{padding:18px 12px!important}}
  .summary-pad,.ad-pad {{padding:14px 12px!important}}
  .brand-name {{font-size:20px!important}}
  .detail-label,.detail-value {{font-size:14px!important;line-height:21px!important}}
}}
"""
_DARK_CSS = f"""
@media (prefers-color-scheme:dark) {{
  .canvas {{background-color:{_DEEP}!important}}
  .content-pad {{background-color:{_SURFACE}!important}}
  .ad-pad,.summary-pad {{background-color:{_DEEP}!important}}
  .heading {{color:{_PEARL}!important}}
  .secondary {{color:{_SOFT}!important}}
  .accent {{color:{_LIME}!important}}
  .rule {{border-color:{_DARK_LINE}!important}}
}}
"""

# Only approved authentication templates can include a validated six-digit
# code in the subject. Never interpolate names, ad copy or other user input.
_OTP_PURPOSES = {
    "verification": "verification",
    "signup_verification": "sign-up",
    "signin_verification": "sign-in",
    "password_reset": "password reset",
}

_COPY = {
    "verification": {
        "subject": "Your First Milk verification code",
        "eyebrow": "ACCOUNT SECURITY", "title": "A fresh start, securely.",
        "intro": "Use this verification code to continue your First Milk request.",
        "panel_title": "Your one-time code",
        "cta": "", "url": None,
        "preheader": "Your one-time verification code expires in 5 minutes.",
    },
    "welcome": {
        "subject": "Welcome to First Milk",
        "eyebrow": "WELCOME TO FIRST MILK", "title": "Fresh essentials. A lovely new routine.",
        "intro": "Welcome to First Milk. Explore the fresh essentials and delivery options available in your account.",
        "panel_title": "Your First Milk journey",
        "cta": "Explore First Milk",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Welcome aboard. Your fresh routine starts here.",
    },
    "order_confirmation": {
        "subject": "Your First Milk order is confirmed",
        "eyebrow": "ORDER CONFIRMED", "title": "Fresh plans, confirmed.",
        "intro": "Your order is confirmed. Review the order and delivery details below.",
        "panel_title": "Order at a glance",
        "cta": "View your order",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Your order confirmation and delivery details are inside.",
    },
    "subscription_confirmation": {
        "subject": "Your First Milk subscription is confirmed",
        "eyebrow": "SUBSCRIPTION CONFIRMED", "title": "Make freshness a habit.",
        "intro": "Your subscription is confirmed. Here is the delivery schedule recorded for your subscription.",
        "panel_title": "Your fresh routine",
        "cta": "Manage your subscription",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Your recurring delivery details, all in one place.",
    },
    "payment_receipt": {
        "subject": "Your First Milk payment receipt",
        "eyebrow": "PAYMENT RECEIVED", "title": "Payment received. Thank you.",
        "intro": "We have received your payment. Keep the details below for your records.",
        "panel_title": "Payment summary",
        "cta": "View your account",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Your payment summary and reference details are inside.",
    },
    "delivery_confirmation": {
        "subject": "Your First Milk delivery is confirmed",
        "eyebrow": "DELIVERY CONFIRMED", "title": "Freshness has arrived.",
        "intro": "Your delivery has been marked complete. Check the details below and contact support if anything needs attention.",
        "panel_title": "Delivery details",
        "cta": "View your delivery",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Your completed delivery details are ready to review.",
    },
    "password_reset": {
        "subject": "Your First Milk password reset code",
        "eyebrow": "PASSWORD RESET", "title": "A secure way back in.",
        "intro": "Use this code to continue the password reset you requested.",
        "panel_title": "Your password reset code",
        "cta": "", "url": None,
        "preheader": "Your password reset code expires in 5 minutes.",
    },
    "security_notice": {
        "subject": "A security update for your First Milk account",
        "eyebrow": "ACCOUNT SECURITY", "title": "Your account, kept in view.",
        "intro": "There is a security update for your First Milk account. Review the event details below.",
        "panel_title": "Security event",
        "cta": "Review your account",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Please review this update about your First Milk account.",
    },
    "driver_approval": {
        "subject": "Your First Milk driver account is approved",
        "eyebrow": "DRIVER ACCOUNT APPROVED", "title": "Ready for your next chapter.",
        "intro": "Your driver account has been approved. Sign in to review your profile and available work information.",
        "panel_title": "Your driver account",
        "cta": "Open the driver portal",
        "url": "https://delivery.firstmilkventure.com/",
        "preheader": "Your driver account is approved. Sign in to continue.",
    },
    "support_update": {
        "subject": "An update on your First Milk support request",
        "eyebrow": "SUPPORT UPDATE", "title": "We are here to help.",
        "intro": "There is an update on your support request. Review the latest information below.",
        "panel_title": "Your support request",
        "cta": "View your support request",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "The latest information about your support request is inside.",
    },
    "offer": {
        "subject": "A fresh offer from First Milk",
        "eyebrow": "SOMETHING FRESH FOR YOU", "title": "",
        "intro": "", "panel_title": "Offer details",
        "cta": "Explore the offer",
        "url": "https://www.firstmilkventure.com/",
        "preheader": "Explore the offer details, eligibility and terms inside.",
    },
}


# v9 purpose-specific variants preserve every original renderer variant above.
for _kind, _subject, _purpose, _title, _intro, _base in (
    ('signup_verification','First Milk — sign-up verification code','Sign up','Verify your new account.','Use this code to finish creating your First Milk account.','verification'),
    ('signin_verification','First Milk — sign-in verification code','Sign in','Confirm your sign-in.','Use this code to complete your First Milk sign-in.','verification'),
    ('admin_invitation','First Milk — administrator invitation','Administrator invitation','Your workspace invitation.','You have been invited to join the First Milk administration workspace.','welcome'),
    ('subscription_created','First Milk — subscription started','Subscription started','Your fresh routine is scheduled.','Your subscription has been created. Review your delivery schedule below.','subscription_confirmation'),
    ('subscription_paused','First Milk — subscription paused','Subscription paused','Your deliveries are paused.','Your subscription is paused. Resume it from My Orders when you are ready.','subscription_confirmation'),
    ('subscription_resumed','First Milk — subscription resumed','Subscription resumed','Your fresh routine is back.','Your subscription has resumed. Future deliveries follow the schedule below.','subscription_confirmation'),
    ('subscription_cancelled','First Milk — subscription cancelled','Subscription cancelled','Your subscription is cancelled.','Future deliveries for this subscription have been stopped. Existing orders retain their recorded status.','subscription_confirmation'),
    ('order_placed','First Milk — order placed','Order placed','Thank you for your order.','We’ve received your order. Here are your delivery and payment details.','order_confirmation'),
    ('order_shipped','First Milk — your order has shipped','Order shipped','Your order is on its way.','Your order has been dispatched. Follow its progress in My Orders.','order_confirmation'),
    ('order_out_for_delivery','First Milk — out for delivery','Out for delivery','Your delivery is on its way.','Your order is out for delivery. Keep your delivery PIN ready.','order_confirmation'),
    ('order_cancelled','First Milk — order cancelled','Order cancelled','Your order has been cancelled.','Your order is cancelled. Review the order details below.','order_confirmation'),
    ('cash_receipt','First Milk — accounts received your cash','Cash received by accounts','Your cash handover is recorded.','Accounts has confirmed receipt of your cash. Your driver balance has been updated.','payment_receipt'),
    ('order_delivered','First Milk — order delivered','Order delivered','Delivered. Thank you!','Your driver has confirmed delivery using your delivery PIN and proof of delivery.','delivery_confirmation'),
):
    _COPY[_kind] = dict(_COPY[_base],subject=_subject,purpose=_purpose,eyebrow=_purpose.upper(),title=_title,intro=_intro,preheader=_intro)
KINDS = tuple(_COPY)


def _value(value: object) -> str:
    return "" if value is None else str(value)


def _escape(value: object) -> str:
    return html.escape(_value(value), quote=True)


def _paragraph(value: object) -> str:
    return _escape(value).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _url(value: object, field: str) -> str:
    """Permit only HTTPS URLs on the known First Milk domains.

    A permitted host does not prove that the path exists or that a preference
    endpoint honors unsubscribe requests. Those remain caller responsibilities.
    """
    if not isinstance(value, str) or not value or re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError(f"{field} must be a valid HTTPS First Milk URL")
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname in ALLOWED_HOSTS
            and parsed.username is None and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{field} must use HTTPS on an allowed First Milk host, without user information or fragments")
    return value


def _details(details: Iterable[tuple[object, object]]) -> list[tuple[str, str]]:
    if isinstance(details, (str, bytes, dict)):
        raise ValueError("details must be a sequence of (label, value) pairs")
    result = []
    try:
        for pair in details:
            if isinstance(pair, (str, bytes, dict)):
                raise ValueError("details must contain (label, value) pairs")
            label, value = pair
            result.append((_value(label), _value(value)))
    except (TypeError, ValueError) as error:
        raise ValueError("details must contain (label, value) pairs") from error
    return result


def _detail_row(label: str, value: str) -> str:
    """Leave IDs, long addresses and descriptions the entire line in narrow inboxes."""
    reference = label in {"Order", "Subscription", "Receipt", "Private invitation code"}
    prominent = label in {"Total", "Amount received", "Delivery PIN"}
    long_row = (reference or len(label) > 13 or len(value) > 20
                or label in {"Delivery address", "Items", "Invited email", "Received by"})
    if label == "Payment":
        value = {"cod due": "Cash on delivery", "cod collected": "Cash collected",
                 "paid": "Paid", "pending": "Pending"}.get(value, value)
    if label == "Items":
        value = re.sub(r"(^|, )([0-9]+)x ", r"\1\2 × ", value)
    key = _paragraph(label)
    display = _paragraph(value)
    weight = "700 18px/25px" if prominent else "600 15px/22px"
    colour = _LIME if prominent else _PEARL
    line = f"border-top:1px solid {_DARK_LINE};"
    caption = f"font:14px/22px Arial,sans-serif;color:{_SOFT};{_WRAP}"
    number = f"font:{weight} Arial,sans-serif;color:{colour};{_WRAP}"
    if long_row:
        if reference:
            number = f"font:700 14px/21px 'Courier New',monospace;color:{_PEARL};{_WRAP}"
        return (
            f'<tr><td colspan="2" style="{line}padding:10px 0;">'
            f'<p class="detail-label" style="margin:0 0 3px;{caption}">{key}</p>'
            f'<p class="detail-value" dir="auto" style="margin:0;{number}">{display}</p></td></tr>'
        )
    return (
        f'<tr><td class="detail-label" width="38%" valign="top" style="{line}padding:10px 6px 10px 0;{caption}">{key}</td>'
        f'<td class="detail-value" valign="top" align="right" style="{line}padding:10px 0;{number}">{display}</td></tr>'
    )


def _summary(title: str, rows: list[tuple[str, str]], code: str, extra: str) -> str:
    entries = "".join(_detail_row(label, value) for label, value in rows)
    details = (f'<table {_TABLE} style="width:100%;table-layout:fixed;border-collapse:collapse;">'
               f'{entries}</table>') if entries else ""
    verification = ""
    if code:
        verification = (
            f'<p style="margin:0 0 8px;font:700 36px/44px Courier New,monospace;letter-spacing:0;user-select:all;-webkit-user-select:all;white-space:nowrap;color:{_PEARL};" dir="ltr" aria-label="Verification code">{_escape(code)}</p>'
            f'<p style="margin:0 0 8px;font:15px/22px Arial,sans-serif;color:{_PEARL};">Expires in <strong>5 minutes</strong>. Use this code once. Never share it with anyone.</p>'
            f'<p style="margin:0 0 16px;font:14px/21px Arial,sans-serif;color:{_SOFT};">Tap the code above your keyboard, or copy the six digits and choose <strong>Paste code</strong> in the portal.</p>'
        )
    if not (verification or details or extra):
        return ""
    return f'''<table {_TABLE} style="width:100%;table-layout:fixed;margin-top:20px;">
<tr><td class="summary-pad" bgcolor="{_MIDNIGHT}" style="background-color:{_MIDNIGHT};padding:20px 18px 14px;border-radius:16px;">
<p style="margin:0 0 12px;color:{_LIME};font:700 12px/18px Arial,sans-serif;letter-spacing:1.3px;">{_escape(title.upper())}</p>
{verification}{details}{extra}</td></tr></table>'''


def _button(action: str | None, label: str) -> str:
    if not action:
        return ""
    return f'''<table {_TABLE} style="width:100%;table-layout:fixed;margin-top:20px;">
<tr><td align="center" bgcolor="{_LIME}" style="background-color:{_LIME};border-radius:14px;mso-padding-alt:15px 18px;">
<a href="{_escape(action)}" style="display:block;padding:15px 18px;border-radius:14px;background-color:{_LIME};color:{_DEEP};font:700 16px/22px Arial,sans-serif;text-decoration:none;text-align:center;mso-padding-alt:0;">{_escape(label)}</a>
</td></tr></table>'''


def _promotion(title: str, description: str, url: str, image: str) -> str:
    art = (f'<img src="{_escape(image)}" alt="{_escape(title)}" width="480" style="display:block;width:100%;max-width:480px;height:auto;border:0;border-radius:10px;margin:0 0 12px;">'
           if image else "")
    return f'''<table {_TABLE} style="width:100%;table-layout:fixed;margin-top:24px;">
<tr><td class="ad-pad" bgcolor="{_PEARL}" style="background-color:{_PEARL};border-radius:14px;padding:20px;{_WRAP}">
<p class="secondary" style="margin:0 0 10px;color:{_MUTED};font:700 11px/17px Arial,sans-serif;letter-spacing:1.2px;">FROM FIRST MILK VENTURE</p>
{art}<h2 class="heading" style="margin:0 0 8px;color:{_MIDNIGHT};font:700 21px/27px Georgia,serif;">{_escape(title)}</h2>
<p class="secondary" style="margin:0 0 12px;color:{_MUTED};font:15px/23px Arial,sans-serif;">{_paragraph(description)}</p>
<a class="accent" href="{_escape(url)}" style="display:inline-block;color:{_MIDNIGHT};font:700 15px/24px Arial,sans-serif;text-decoration:underline;">Discover First Milk →</a>
</td></tr></table>'''


def build_email(
    kind: str,
    *,
    name: str = "",
    code: str = "",
    include_code_in_subject: bool = False,
    details: Iterable[tuple[object, object]] = (),
    message: str = "",
    action_url: str | None = None,
    offer_title: str = "",
    offer_description: str = "",
    offer_terms: str = "",
    unsubscribe_url: str | None = None,
    company_ad: dict | None = None,
) -> dict[str, str]:
    """Return subject/html/text for one of KINDS, without sending anything.

    Verification and password-reset codes must be six ASCII digits issued by the
    caller's existing authentication flow; this renderer neither generates nor
    validates codes against a database. Its displayed expiry is five minutes.
    The customer authentication sender opts in to code-first subjects. Other
    callers retain the fixed subjects, including staff verification emails.

    details is a sequence of label/value pairs, for example
    (("Order", "FMV-123"), ("Total", "INR 120.00")). All supplied content is
    treated as text and HTML-escaped. Pass accurate values from a verified event.

    Offers require a title, description, terms and a working unsubscribe_url on
    an allowed First Milk host. No unsubscribe endpoint is created by rendering.
    action_url=None uses the variant's public portal link; OTP variants have no
    button by default. Supplying a URL overrides that link after validation.
    """
    if kind not in _COPY:
        raise ValueError("Unknown email kind. Choose one of: " + ", ".join(KINDS))
    content = _COPY[kind]
    is_otp = kind in _OTP_PURPOSES
    if is_otp and (not isinstance(code, str) or re.fullmatch(r"[0-9]{6}", code) is None):
        raise ValueError("code must contain exactly six ASCII digits")
    rows = _details(details)
    purpose = content.get("purpose", content["eyebrow"].title())
    if kind == "offer":
        if not all(isinstance(value, str) and value.strip() for value in (offer_title, offer_description, offer_terms)):
            raise ValueError("offer requires a title, description and terms")
        if not unsubscribe_url:
            raise ValueError("offer requires a working unsubscribe_url")
    unsubscribe = _url(unsubscribe_url, "unsubscribe_url") if unsubscribe_url is not None else None
    selected_url = action_url if action_url is not None else content["url"]
    action = _url(selected_url, "action_url") if selected_url is not None else None
    title = offer_title if kind == "offer" else content["title"]
    intro = offer_description if kind == "offer" else content["intro"]
    greeting = "Hello " + _value(name).strip() + "," if _value(name).strip() else "Hello,"
    # The purpose is already in the visible eyebrow. Retain it in plain text.
    extra = ""
    if kind == "welcome" and not rows:
        extra = f'<p style="margin:0;font:15px/23px Arial,sans-serif;color:{_PEARL};">Explore the catalog and choose a delivery schedule that suits you.</p>'
    if kind == "offer":
        extra = (f'<p style="margin:8px 0 6px;font:700 12px/18px Arial,sans-serif;color:{_LIME};letter-spacing:1px;">TERMS &amp; ELIGIBILITY</p>'
                 f'<p style="margin:0;font:15px/23px Arial,sans-serif;color:{_PEARL};{_WRAP}">{_paragraph(offer_terms)}</p>')
    panel = _summary(content["panel_title"], rows, code if is_otp else "", extra)
    message_block = (
        f'<p class="heading" style="margin:18px 0 0;font:15px/24px Arial,sans-serif;color:{_MIDNIGHT};{_WRAP}">{_paragraph(message)}</p>'
        if _value(message).strip() else ""
    )
    button = _button(action, content["cta"] or "Open First Milk")
    safety_note = (
        "If you did not request this code, you can ignore this email. Your password will not change unless you complete the reset."
        if kind == "password_reset" else
        "If you did not request this code, you can ignore this email."
        if is_otp else
        "If you do not recognize this activity, open First Milk directly and contact support."
        if kind == "security_notice" else
        "Need help? Open your First Milk portal to contact support."
    )
    unsubscribe_block = (
        '<p style="margin:12px 0 0;font:12px/20px Arial,sans-serif;color:' + _SOFT + ';"><a href="' + _escape(unsubscribe) + '" style="color:' + _LIME + ';text-decoration:underline;">Unsubscribe from promotional emails</a></p>'
        if unsubscribe else ""
    )
    ad = company_ad or {}
    ad_title = _value(ad.get('title') or 'Fresh essentials, delivered.')
    ad_description = _value(ad.get('description') or 'Choose milk, ghee, curd or butter for your next delivery, or set up a regular order.')
    ad_url = _url(ad.get('action_url') or 'https://www.firstmilkventure.com/', 'company ad link')
    ad_image = _url(ad['image_url'], 'company ad image') if ad.get('image_url') else ''
    ad_block = _promotion(ad_title, ad_description, ad_url, ad_image)
    subject, preheader = content["subject"], content["preheader"]
    if is_otp:
        code_line = f"{code} is your First Milk {_OTP_PURPOSES[kind]} code"
        preheader = f"{code_line}. Expires in 5 minutes."
        if include_code_in_subject:
            subject = code_line
    # Gmail mobile uses the explicit meta opt-out to avoid reversing the navy
    # panels. Mail clients supporting CSS dark mode can opt into the dark sheet.
    html_body = f'''<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only">
<meta name="x-apple-disable-message-reformatting">
<title>{_escape(content["subject"])}</title>
<style>{_CUSTOM_CSS}</style><style>{_DARK_CSS}</style>
</head>
<body class="canvas" bgcolor="{_PEARL}" style="margin:0;padding:0;background-color:{_PEARL};font-family:Arial,sans-serif;">
<div style="display:none;max-height:0;overflow:hidden;font-size:1px;line-height:1px;color:{_PEARL};mso-hide:all;">{_escape(preheader)}</div>
<table {_TABLE} class="canvas" bgcolor="{_PEARL}" style="width:100%;background-color:{_PEARL};table-layout:fixed;"><tr><td class="outer-pad" align="center" style="padding:24px 8px;">
<!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
<table {_TABLE} class="email-shell" style="width:100%;max-width:600px;table-layout:fixed;">
<tr><td class="brand-pad" bgcolor="{_MIDNIGHT}" style="background-color:{_MIDNIGHT};padding:22px 22px;border-radius:20px 20px 0 0;border-bottom:4px solid {_LIME};">
<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="middle" style="padding:0 14px 0 0;">
<img class="brand-icon" src="https://customer.firstmilkventure.com/assets/brand/fmv-icon.png" width="64" height="64" alt="First Milk Venture official logo" style="display:block;width:64px;height:64px;border:0;background-color:{_PEARL};border-radius:14px;color:{_MIDNIGHT};font-size:10px;"></td>
<td valign="middle"><p class="brand-name" style="margin:0;font:700 25px/30px Arial,sans-serif;letter-spacing:-0.5px;color:{_PEARL};">First Milk<span style="color:{_LIME};">.</span></p>
<p style="margin:3px 0 0;font:700 11px/16px Arial,sans-serif;letter-spacing:3px;color:{_SOFT};">VENTURE</p></td>
</tr></table></td></tr>
<tr><td class="content-pad" bgcolor="{_PAPER}" style="background-color:{_PAPER};padding:30px 22px;{_WRAP}">
<p class="accent" style="margin:0 0 9px;font:700 12px/18px Arial,sans-serif;letter-spacing:1.4px;color:{_MIDNIGHT};">{_escape(content["eyebrow"])}</p>
<h1 class="heading email-title" style="margin:0 0 18px;font:700 34px/40px Georgia,serif;color:{_MIDNIGHT};letter-spacing:-0.6px;">{_escape(title)}</h1>
<p class="heading" style="margin:0 0 6px;font:700 16px/24px Arial,sans-serif;color:{_MIDNIGHT};">{_escape(greeting)}</p>
<p class="secondary" style="margin:0;font:16px/25px Arial,sans-serif;color:{_MUTED};">{_paragraph(intro)}</p>
{panel}{message_block}{button}{ad_block}
<p class="secondary rule" style="margin:22px 0 0;padding-top:17px;border-top:1px solid {_LINE};font:14px/21px Arial,sans-serif;color:{_MUTED};">{_escape(safety_note)}</p>
</td></tr>
<tr><td class="footer-pad" bgcolor="{_DEEP}" style="padding:20px 22px;background-color:{_DEEP};border-radius:0 0 20px 20px;">
<p style="margin:0;font:700 15px/22px Arial,sans-serif;color:{_PEARL};">First Milk Venture<span style="color:{_LIME};">.</span></p>{unsubscribe_block}</td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr></table></body></html>'''
    plain = ["FIRST MILK VENTURE", "", title, "", greeting, intro]
    if is_otp:
        plain = [code + " is your First Milk verification code.", ""] + plain
        plain += ["", content["panel_title"] + ": " + code,
                  "Expires in 5 minutes. Use this code once. Never share it with anyone.",
                  "Use the keyboard code suggestion, or copy the six digits and choose Paste code in the portal. Suggestions depend on your mail app and device settings."]
    plain += ["", f"Purpose: {purpose}"]
    plain += [f"{label}: {value}" for label, value in rows]
    if kind == "welcome" and not rows:
        plain += ["", "Explore the catalog. Review delivery options. Keep your account details up to date."]
    if kind == "offer":
        plain += ["", "Terms & eligibility: " + offer_terms]
    if _value(message).strip():
        plain += ["", _value(message)]
    if action:
        plain += ["", (content["cta"] or "Open First Milk") + ": " + action]
    plain += ["", safety_note, "", "First Milk Venture"]
    plain += ["", "FROM FIRST MILK VENTURE", ad_title, ad_description, "Discover First Milk: " + ad_url]
    if unsubscribe:
        plain += ["Unsubscribe from promotional emails: " + unsubscribe]
    return {"subject": subject, "html": html_body, "text": "\n".join(plain)}
