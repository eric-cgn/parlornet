# Auth and deployment

This file covers who may connect to a parlor. architecture.md has the layering.

## Deployments

- **LAN / event (e.g. VCF):** one server, no accounts. The network is the trust boundary. `SIGNIN name` claims a handle (sign-in `none`, with `REGISTER name` after `ERROR NOPLAYER`) for as long as the connection lasts. The operator can end a table in the admin menus, and open tables expire.
- **Open internet:** the server keeps its own accounts (accounts.md): sign-in by password, sign-up by email, with rate limits and lockouts in the core. The native protocol on 6501 is plain text and open to the internet, because period machines cannot do TLS. Server extensions speak the other protocols and ParlorNet Play adds HTTPS; each signs its players in through the core over its own trusted channel, and the core asks them the same questions it asks a native client.

## Notifications

Notifications are layer 4 of architecture.md. ParlorNet Play sends push notifications (play-notifications.md), and the server mails invitations when the operator turns that on (accounts.md, Invitation mail).
