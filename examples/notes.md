# HTTP caching

## Freshness

**Cache-Control** - the header that tells a cache how long a response stays fresh.

A response is fresh while its age is less than the lifetime in max-age. The browser can reuse a fresh response without asking the server.

## Validation

An ETag is a short fingerprint of one version of a resource. The server sends it with the response, and the client sends it back in If-None-Match.

If the fingerprint still matches, the server answers 304 Not Modified and sends no body. This saves bandwidth but still costs one round trip.

## Shared caches

- **Vary** lists the request headers that change the response.
- **stale-while-revalidate** lets a cache serve an old copy while it fetches a new one.
- A shared cache stores one copy for many users.
- A private cache stores one copy for one user.

## Status codes

A 200 response can be stored. A 206 partial response needs care. A 304 response updates the stored copy.
