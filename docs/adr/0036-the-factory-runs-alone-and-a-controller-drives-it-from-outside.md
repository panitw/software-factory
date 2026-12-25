---
status: accepted
---

# The factory runs alone, and a controller drives it from outside

A team can run the factory with nothing but a coding agent and its workspace. Some want another program to drive it: start an Intent, show people where it stands, pass on their answers and check what the agent writes. Such a **Controller** exists already, and more may follow. Each could pull the factory towards itself, with a setting here and a special case there, until the factory no longer works without it.

From v2.31.1 the boundary is written down.

- **The factory doesn't know about controllers.** No skill, setting or helper command names one, looks for one or calls one. A test keeps their names out of `skills/`.
- **A controller uses the doors a DEV uses:** the same `/factory` messages and answers in the agent's session, and the helper's commands with `--json`. There is no second way in, so nothing works only with a controller.
- **What it can rely on is listed** (spec §7, "Driving the factory from a controller"): which commands record nothing, and which JSON fields keep their name and meaning. Tests hold both.
- **A person still decides.** A controller passes on what a person decided at a stop of §6. It gets no stop of its own to skip, and no role in `--by`.
- **The trail is written only through the helper,** never by a controller.

## Considered Options

- **An API or a server in the factory.** Rejected: the factory would have to run as a service, with sign-in of its own, for something a command with JSON output does already.
- **Events or callbacks to a controller.** Rejected for now: the factory would have to know its controller. One can watch the trail and `status` instead.
- **A promise to one controller by name.** Rejected: the next one would need its own.
