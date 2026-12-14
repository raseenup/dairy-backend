"""Branding regression: first-party official logo in operational email HTML."""
from email_templates import build_email


def test_fmv_identity_in_verification_email():
    mail=build_email('signin_verification', code='123456')
    html=mail['html']
    assert 'https://customer.firstmilkventure.com/assets/brand/fmv-icon.png' in html
    assert 'alt="First Milk Venture official logo"' in html
    assert 'FIRST MILK' in html
    assert '123456' in mail['text']
    assert '<script' not in html.lower()
    assert 'media.canva.com' not in html
    assert 'https://customer.firstmilkventure.com/assets/brand/' in html


def test_fmv_identity_in_delivery_or_finance_email():
    mail=build_email('order_confirmation',name='Customer')
    html=mail['html']
    assert html.count('fmv-icon.png')==1
    assert 'First Milk Venture' in mail['text']
    assert '64px' in html


def test_customer_code_subject_preserves_zeros_and_rejects_header_input():
    import pytest
    for kind,purpose in [('verification','verification'),('signup_verification','sign-up'),
                         ('signin_verification','sign-in'),('password_reset','password reset')]:
        mail=build_email(kind,code='001258',name='Untrusted\r\nSubject: other',include_code_in_subject=True)
        assert mail['subject']==f'001258 is your First Milk {purpose} code'
        assert mail['text'].startswith('001258 ') and '>001258</p>' in mail['html']
        assert '001258' not in build_email(kind,code='987654',include_code_in_subject=True)['subject']
        for invalid in ('12345','1234567','１２３４５６','123456\r\nBcc: test@example.com'):
            with pytest.raises(ValueError):
                build_email(kind,code=invalid,include_code_in_subject=True)
    assert build_email('order_placed',code='001258',include_code_in_subject=True)['subject']==build_email('order_placed')['subject']


def test_every_message_keeps_the_portal_palette_without_a_stylesheet():
    import re
    from email_templates import KINDS
    for kind in KINDS:
        params = {}
        if 'verification' in kind or kind == 'password_reset':
            params['code'] = '001258'
        if kind == 'offer':
            params.update(offer_title='Example', offer_description='Details',
                          offer_terms='Terms', unsubscribe_url='https://www.firstmilkventure.com/preferences')
        mail = build_email(kind, details=[('Reference', '123')], **params)
        html = mail['html']
        assert '<meta name="color-scheme" content="light only">' in html
        assert '@media (prefers-color-scheme:dark)' in html
        inline = re.sub(r'<style>.*?</style>', '', html, flags=re.S)
        for tone in ('#0B3048', '#F2F0E9', '#B9F12F', '#061B29'):
            assert tone in inline, (kind, tone)
        assert 'table-layout:fixed' in inline
        assert 'fmv-icon.png' in inline
        assert not re.search(r'<(script|iframe|form|link)\b', inline, re.I)
        if 'code' in params:
            assert 'aria-label="Verification code">001258</p>' in inline
            assert '001258' not in mail['subject']
            assert mail['text'].startswith('001258 ')
        if kind == 'offer':
            assert 'Unsubscribe from promotional emails' in inline


def test_order_identifiers_get_a_full_row_and_safe_customer_text():
    reference = 'FMV-' + 'a' * 20
    mail = build_email('order_placed', name='A & B',
                       details=[('Order', reference), ('Items', '4x Farm Fresh Milk'),
                                ('Payment', 'cod due'), ('Total', 'INR 240.00'),
                                ('Delivery address', '<script>not markup</script>')],
                       company_ad={'title': 'Milk & butter', 'description': '<img onerror=bad>'})
    html = mail['html']
    assert 'colspan="2"' in html.split(reference)[0]
    assert html.count(reference) == 1 and reference in mail['text']
    assert '4 × Farm Fresh Milk' in html and 'Cash on delivery' in html
    assert 'INR 240.00' in html and 'INR 240.00' in mail['text']
    assert 'A &amp; B' in html and 'Milk &amp; butter' in html
    assert '&lt;script&gt;' in html and '<script>' not in html
    assert '&lt;img onerror=bad&gt;' in html and '<img onerror' not in html
    assert 'Purpose: Order placed' in mail['text']


def test_template_changes_preserve_link_restrictions():
    import pytest
    for unsafe in ('http://firstmilkventure.com/', 'https://example.org/',
                   'https://firstmilkventure.com@example.org/', 'javascript:alert(1)'):
        with pytest.raises(ValueError):
            build_email('order_placed', action_url=unsafe)
        with pytest.raises(ValueError):
            build_email('welcome', company_ad={'image_url': unsafe})
