"""An agent's page that opens with a link, hosted by Evokai.

Nothing is public until an owner of the application makes a page for one agent (and the ``page``
channel is granted: it is off by default). The page's address ends with a secret of 256 bits in its
fragment (``{base}/p/#<secret>``), the part a browser never sends: it reaches no access log and no
``Referer``. Only its hash is stored; it can be revoked, and it can expire.

Who opens the page is a **visitor** with a random identity in an HttpOnly cookie of that page, so
one visitor's conversation is never another's. A visitor is nobody Evokai can act as: no connected
accounts, no server that needs the person's own credential, no memory, no files. A page may ask
people to sign in with the console's single sign-on instead (``sign_in``): then they are the person
the provider vouches for, and the accounts they connect there work.

A visitor and a person belong to one page (``policy.subject``): a conversation, a memory or a
connected account of one page is nothing on another, whose rights may differ.

A session opened from a page carries its id (``SessionClaims.page``). Such a token reaches only the
routes of ``policy.ROUTES``, stops working as soon as the link does (``Auth.session``), and its
messages are counted against the page's limits (``policy.admit``) beside the application's caps.
"""
