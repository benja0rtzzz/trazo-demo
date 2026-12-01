# Suggested direction, not a plan

This is the maintainer's suggestion for where the demo could go next. It is not a plan, not decided, and
nothing here is scheduled.

**One Loom core, many bots.** Loom stays one domain-neutral core. Each service bot (parking, dentist, barbershop)
is its own bundle: its own capabilities, principles and handlers, with no service logic in Loom itself. A new
service should be a new bundle and a new handler module, not a change to the core.

**Demos stay local.** The web app plus the local scenario server is enough to show a failing backend reaching
the customer as failed, and a held action waiting for a person. Keep that path working so every bot can be
shown the same way.

**A cheap remote model.** Inference goes through OpenRouter with a small, inexpensive model. The bundle names
the model; the key stays in the environment of the shell that starts Loom.

**A real messaging-app connector next.** The page stands in for a customer's chat. The next real step is a
connector to a messaging app, so a customer talks to a bot where they already are. Keep the bundle unchanged
when that connector arrives.

**Customers identified per turn, later.** Today a token names the calling app, not the customer. Later, each
turn should carry which customer is speaking, so one app can serve many customers without mixing their bookings.

Open questions: how a scheduled cycle serves a bundle with no goal, and where the model key lives once it moves
out of the shell.
