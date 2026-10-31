# Verified source transport

The crawler upgrades a same-host HTTP redirect to HTTPS before making the next request. It never sends the HTTP request. Cross-host HTTP redirects, custom ports, private addresses, and forwarding authorization to another host remain prohibited. This resolves the observed TJMG root redirect to its portal without a hostname-specific exception.

The public intermediate bundle at `backend/reference_data/tls_intermediates.pem` supplements incomplete server certificate chains. System root trust and hostname verification remain required; partial-chain trust is explicitly disabled. `DENTRO_TLS_INTERMEDIATES` can select a replacement bundle. Invalid bundles fail rather than falling back to unverified TLS.

On 2026-10-31, Jornal Minas Gerais served a leaf issued by **Sectigo Public Server Authentication CA DV R36**, but supplied **Valid Certificadora RSA DV SSL CA 2** as its intermediate. The correct intermediate was obtained from the leaf's literal CA Issuers address, `http://crt.sectigo.com/SectigoPublicServerAuthenticationCADVR36.crt`, then verified against the host's system roots before inclusion. The issuer's [official certificate directory](https://support.sectigo.com/Com_KnowledgeDetailPage?Id=kA0Uj0000003eov) documents this intermediate.

The bundled certificate's SHA-256 fingerprint is `8C:54:C3:34:B6:6B:A4:E4:26:77:2A:F4:A3:F9:13:6C:19:A1:AE:C7:29:FD:B2:8C:53:5C:07:A5:A4:EF:22:E0`. Its validity ends on 2036-03-21. It is a public CA certificate, contains no private key, and does not replace the system root store.

The bare-metal verification command was `openssl verify -CAfile /etc/ssl/certs/ca-certificates.crt -untrusted /tmp/dentro-sectigo-r36.pem /tmp/dentro-jmg-cert-0.pem`; its result was `/tmp/dentro-jmg-cert-0.pem: OK`. The corrected crawler downloaded 27,709 bytes from Jornal Minas Gerais with verified TLS and 326,496 bytes from the TJMG portal through the upgraded redirect. These transport checks alone do not establish publication coverage.

Disabling certificate checks was rejected because a reachable response would no longer prove the publisher's identity.

# Configured publication readers

`reader_templates.json` contains source addresses and protocol mappings as reviewed data. Bootstrap stages a recipe only when its original address still matches the registry, the source has no working reader, and no human authority decision would be replaced. It records the recipe digest and checksummed research links, then queues validation. Staging does not enable collection.

Validation executes the same configured listing parser and document reader used by collection. It supports embedded JSON search results, anonymous session tokens, daily edition requests, observed continuation cursors, and JSON/base64/CMS PDF envelopes. An institutional homepage alone cannot pass: the validator must follow observed links to a publication. Original responses and extracted document evidence remain archived. Gazette-specific headings can be declared as `publication_markers` in recipe data.

The DOU recipe uses the date format and continuation fields observed in its own search form. The BH recipe supplies the required date and maps the API's observed document hash and prefix. The Jornal Minas Gerais recipe uses its public anonymous-session endpoint and decodes the signed PDF envelope returned by its API. The obsolete IOF address shares that replacement recipe. These are data records interpreted by reusable readers, not publisher-specific Python services.

An isolated browser service was considered for the court HTTP 403 failures. Five tested court portals instead accepted a complete compatibility User-Agent that explicitly identifies Dentro as a crawler, avoiding a new browser dependency. Website access alone still does not count as publication extraction.

Court readers can scope listing and document HTML to observed content tags or classes. Validation and collection share publication-link ranking, exclude unrelated configured navigation, and preserve genuine organizer URLs printed in notice text. Models and unrelated forms cannot serve as reader-validation samples when excluded by the recipe. The four-year catalog boundary also applies during sample navigation.

TSE is a separate case: the ordinary HTTP request remains denied, while an isolated diagnostic session in the host's existing Firefox loaded both the portal and diary. A reusable container-based browser fallback has been proposed but is not installed pending dependency approval. The diagnostic browser session was closed; it is not a deployed crawler service.

# Public form publications

The `form` reader opens a fresh anonymous session, submits only controls observed in the configured form, and parses dated publication rows. It reads a literal download-event value without executing JavaScript. Each download repeats the search and matches the edition's stable title/date identity before using its current event and hidden state. Requests remain on the configured HTTPS origin. Search cursors contain edition identifiers and date boundaries, never reusable cookies or hidden form state; raw responses remain in the private evidence archive.

Shared protocols in `reader_templates.json` resolve institution parameters when staged; escaped date templates remain available for the actual collection window. The Justiça do Trabalho recipe selects the administrative caderno, not judicial case notifications. The current form protocol accepts at most eight dates per request and does not claim support for arbitrary JavaScript, CAPTCHA, or form pagination. A successful reading sample does not establish complete historical coverage.

The source agent chooses only among links observed on official evidence pages. Both decisions use structured JSON output, independently checked literal evidence, and actual publication extraction before activation. A model or reader failure is retained with its concrete error and retried through the PostgreSQL queue; exhausted attempts become eligible again after a daily cooldown. Publisher-specific executable services were rejected in favor of shared readers and data mappings.
