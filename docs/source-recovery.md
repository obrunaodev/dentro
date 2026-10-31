# Verified source transport

The crawler upgrades a same-host HTTP redirect to HTTPS before making the next request. It never sends the HTTP request. Cross-host HTTP redirects, custom ports, private addresses, and forwarding authorization to another host remain prohibited. This resolves the observed TJMG root redirect to its portal without a hostname-specific exception.

The public intermediate bundle at `backend/reference_data/tls_intermediates.pem` supplements incomplete server certificate chains. System root trust and hostname verification remain required; partial-chain trust is explicitly disabled. `DENTRO_TLS_INTERMEDIATES` can select a replacement bundle. Invalid bundles fail rather than falling back to unverified TLS.

On 2026-10-31, Jornal Minas Gerais served a leaf issued by **Sectigo Public Server Authentication CA DV R36**, but supplied **Valid Certificadora RSA DV SSL CA 2** as its intermediate. The correct intermediate was obtained from the leaf's literal CA Issuers address, `http://crt.sectigo.com/SectigoPublicServerAuthenticationCADVR36.crt`, then verified against the host's system roots before inclusion. The issuer's [official certificate directory](https://support.sectigo.com/Com_KnowledgeDetailPage?Id=kA0Uj0000003eov) documents this intermediate.

The bundled certificate's SHA-256 fingerprint is `8C:54:C3:34:B6:6B:A4:E4:26:77:2A:F4:A3:F9:13:6C:19:A1:AE:C7:29:FD:B2:8C:53:5C:07:A5:A4:EF:22:E0`. Its validity ends on 2036-03-21. It is a public CA certificate, contains no private key, and does not replace the system root store.

The bare-metal verification command was `openssl verify -CAfile /etc/ssl/certs/ca-certificates.crt -untrusted /tmp/dentro-sectigo-r36.pem /tmp/dentro-jmg-cert-0.pem`; its result was `/tmp/dentro-jmg-cert-0.pem: OK`. The corrected crawler downloaded 27,709 bytes from Jornal Minas Gerais with verified TLS and 326,496 bytes from the TJMG portal through the upgraded redirect. These transport checks alone do not establish publication coverage.

Disabling certificate checks was rejected because a reachable response would no longer prove the publisher's identity.
