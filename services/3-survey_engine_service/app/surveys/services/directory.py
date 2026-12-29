"""Organization-bound, read-only directory connectors and Graph mail transport."""
import ssl
from urllib.parse import quote, urlsplit

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


def capabilities(organization):
    enabled = bool(settings.DIRECTORY_ORG and settings.DIRECTORY_ORG == organization)
    graph = enabled and all((settings.ENTRA_TENANT_ID, settings.ENTRA_CLIENT_ID, settings.ENTRA_CLIENT_SECRET))
    smtp = bool(settings.EMAIL_HOST and settings.DEFAULT_FROM_EMAIL and
                settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend")
    return {
        "ad": {"directory": enabled and all((settings.AD_HOST, settings.AD_BASE_DN, settings.AD_BIND_DN,
                                              settings.AD_BIND_PASSWORD)), "mail": smtp},
        "entra": {"directory": graph, "mail": graph and bool(settings.GRAPH_SENDER)},
    }


def graph_headers():
    tenant = quote(settings.ENTRA_TENANT_ID, safe="")
    response = requests.post(
        f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        data={"client_id": settings.ENTRA_CLIENT_ID, "client_secret": settings.ENTRA_CLIENT_SECRET,
              "grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default"},
        timeout=10, allow_redirects=False,
    )
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def entra_contacts():
    headers = graph_headers()
    url = "https://graph.microsoft.com/v1.0/users?$select=mail,accountEnabled&$top=999"
    while url:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com" or parsed.path != "/v1.0/users":
            raise ValueError("Invalid directory pagination")
        response = requests.get(url, headers=headers, timeout=10, allow_redirects=False)
        response.raise_for_status()
        data = response.json()
        for row in data["value"]:
            if row.get("accountEnabled") is True:
                yield row.get("mail")
        url = data.get("@odata.nextLink")


def ad_contacts():
    from ldap3 import Connection, Server, Tls
    tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=settings.AD_CA_FILE or None)
    server = Server(settings.AD_HOST, port=636, use_ssl=True, tls=tls, connect_timeout=8)
    with Connection(server, user=settings.AD_BIND_DN, password=settings.AD_BIND_PASSWORD,
                    auto_referrals=False, read_only=True, raise_exceptions=True, receive_timeout=15) as conn:
        entries = conn.extend.standard.paged_search(
            settings.AD_BASE_DN,
            "(&(objectCategory=person)(objectClass=user)(mail=*)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))",
            attributes=["mail"], paged_size=500, generator=True,
        )
        for entry in entries:
            if entry["type"] == "searchResEntry":
                value = entry["attributes"]["mail"]
                yield value[0] if isinstance(value, list) and value else value


def contacts(provider):
    addresses = {}
    source = entra_contacts if provider == "entra" else ad_contacts
    for address in source():
        if not isinstance(address, str) or len(address) > 254:
            continue
        try:
            validate_email(address)
        except ValidationError:
            continue
        addresses.setdefault(address.casefold(), address)
        if len(addresses) > 10000:
            raise ValueError("Directory too large")
    return sorted(addresses.values(), key=str.casefold)


def graph_send(address, subject, html):
    sender = quote(settings.GRAPH_SENDER, safe="")
    response = requests.post(
        f"https://graph.microsoft.com/v1.0/users/{sender}/sendMail",
        headers=graph_headers(), timeout=12, allow_redirects=False,
        json={"message": {"subject": subject, "body": {"contentType": "HTML", "content": html},
                          "toRecipients": [{"emailAddress": {"address": address}}]}},
    )
    if response.status_code != 202:
        raise RuntimeError("Graph did not accept the message")
