# Windows SMTP egress by Zabbix agent active

> Zabbix 8.0 template: can a Windows mail server send mail out. It uses one standard agent key and nothing else.

The template raises a problem when the mail machine cannot open a connection to port 25 of any external
mail server. It needs no scripts on the host, no UserParameter and no agent config change.

This file describes the English template `template/windows_smtp_egress_en.yaml`. The Russian version of the
same template is `template/windows_smtp_egress.yaml`, described in [README.md](README.md). Both files share
UUIDs and the template name, so importing either one updates an installed template in place and keeps its
history. Import one of the two.

**Author:** Konstantin Tyutyunnik · [itforprof.com](https://itforprof.com) · MIT

## Why

A mail server queue cannot tell a broken egress path from a dead recipient: in both cases the message
waits with a status like `4.4.1 Cannot connect to host`. A rule such as "messages to several domains are
stuck" fires on a mailing to a few dead addresses and stays silent in a quiet hour with no outgoing mail.
Sent-message counters do not help either. At night and on weekends there may be no sends at all, and on
some servers, Kerio Connect for one, the "transmitted" counter includes delivery to local mailboxes.

The template checks the path, not the mail. Every 5 minutes the agent on the mail machine opens a
connection to port 25 of several public MX hosts, waits for the `220` greeting and disconnects. No message
is sent. The connection takes the same path as the mail: NAT, port 25 at the provider and on the gateway,
the machine's DNS. The check works whatever the traffic, at night too.

## What is collected

| Element | Key | Interval |
|---|---|---|
| Target discovery (Script) | `smtp.egress.targets.discovery` | 1 h |
| Target answer on :25 (prototype) | `net.tcp.service[smtp,{#TARGET},25]` | 5 min |
| Targets answered | `smtp.egress.answered` | 5 min |
| Targets reporting | `smtp.egress.reporting` | 5 min |
| Targets total | `smtp.egress.total` | 5 min |
| Agent online | `smtp.egress.agent` | 5 min |

- **Targets.** The list comes from the `{$SMTP.EGRESS.TARGETS}` macro: MX host names or IP addresses,
  comma-separated. The discovery rule drops spaces, empty entries and duplicates. An empty list, or a name
  that would break the item key, makes the rule unsupported. Targets found earlier keep being checked. A
  target removed from the list is disabled at once and deleted after 7 days.
- **Check.** `net.tcp.service[smtp,…]` returns 1 if the target accepted the connection and sent a `220`
  line (the agent skips multi-line `220-`). It returns 0 on no connection, no greeting, or a name that did
  not resolve. The wait is `{$SMTP.EGRESS.TIMEOUT}`, the item's own timeout.
- **Counting.** Three calculated items count targets with `count()`. Over an empty set `count()` returns 0,
  while `sum()` fails and would make the item unsupported exactly when it is needed. `smtp.egress.total`
  also counts unsupported checks, because `last_foreach` skips them.
- **Why the discovery rule is a Script.** Keys without parameters (`agent.hostname`, `system.localtime`)
  already exist in `Windows by Zabbix agent active`, and an item key must be unique on a host. A Script
  rule needs no master item. The macro reaches the script as a parameter, not as text: servers and
  proxies before 7.0.9 and 7.2.3 cache a script together with the substituted macros and miss later edits
  (ZBX-25568).

## Triggers

| Trigger | Severity | Fires when |
|---|---|---|
| `SMTP egress: no egress on :25` | Average | no target answered within `{$SMTP.EGRESS.PERIOD}` while the checks report |
| `SMTP egress: check is not collected` | Warning | targets exist, but no check has reported for `{$SMTP.EGRESS.NODATA}` |
| `SMTP egress: no check targets` | Warning | the host has had no checks for `{$SMTP.EGRESS.PERIOD}`: the list is empty or invalid |

- **"No target".** One silent target means a problem at that provider, not yours. So only the silence of
  all targets at once, three cycles in a row, raises the problem, and only if the probes reported for that
  whole window. After a data gap (reboot, agent outage) the counters record zeros, so one failed probe right
  after data resumes does not raise it. A short resolver or gateway glitch does not either.
- **All triggers depend on `Windows: Zabbix agent is not available`.** When the agent is down, you get one
  problem about the agent. The `{$SMTP.EGRESS.NODATA}` window (40 minutes) is longer than the agent timeout
  (`{$AGENT.NODATA_TIMEOUT}`, 30 minutes) plus the check interval.
- **"Check is not collected"** catches checks that became unsupported while the agent is alive: the key is
  denied by `DenyKey`, or the agent is too old. Without it, "no egress" would quietly turn "unknown". It fires
  only if the agent was online for the whole window (`smtp.egress.agent` counts `agent.ping`), so after an agent
  outage the problem waits until the agent has been back online for a whole window.
- The operational data of "no egress" shows "Answered N of M".
- **Warnings wait for a full window of history.** Right after linking the counters have a single value, and it
  is 0. Both Warnings fire only when `smtp.egress.total` already has a value at the start of the window
  (`#1:now-window`).

## Requirements

- Zabbix 8.0.
- Zabbix agent or agent 2 on Windows in active mode.
- `Windows by Zabbix agent active` linked to the host. The template's triggers depend on its trigger, and
  Zabbix links a template with such a dependency only together with it. A host with the passive
  `Windows by Zabbix agent` will not take this template.
- The machine can resolve the target names in DNS.

## Installation

1. Check the key on the host as the agent service account:

   ```powershell
   & 'C:\Program Files\Zabbix Agent 2\zabbix_agent2.exe' -t "net.tcp.service[smtp,gmail-smtp-in.l.google.com,25]"
   ```

   A `1` at the end of the output line means egress works, `0` means it does not.

2. Import the YAML (Data collection → Templates → Import) and link the template to the host next to
   `Windows by Zabbix agent active`.

3. For your own target list, set `{$SMTP.EGRESS.TARGETS}` on the host and press "Execute now" on the
   discovery rule. Checks for the new targets appear at once, first values within 5 minutes.

## Macros

| Macro | Value | Meaning |
|---|---|---|
| `{$SMTP.EGRESS.TARGETS}` | `gmail-smtp-in.l.google.com,mx.yandex.ru,mxs.mail.ru` | targets, comma-separated. At least three, at different providers: with one target, one provider's outage reads as an egress failure |
| `{$SMTP.EGRESS.PERIOD}` | `15m` | window: a target's answer counts for this long, and no answers for this long opens the problem. At least three check intervals |
| `{$SMTP.EGRESS.TIMEOUT}` | `10s` | how long to wait for the `220` greeting. Some servers answer slowly on purpose; too short a wait gives a false 0 |
| `{$SMTP.EGRESS.NODATA}` | `40m` | the "check is not collected" window. Must exceed `{$AGENT.NODATA_TIMEOUT}` plus 5 minutes |

Each target gets one connection every 5 minutes from each machine: greeting and `QUIT`, no messages.

## What the template does not catch

- **Port 25 blocked only for the mail server process.** The agent runs the check, not the mail server. If a
  firewall or antivirus closes port 25 to the mail server only, the probe still returns 1. The reverse case:
  if port 25 is closed to every program except the mail server, the problem stays open while mail flows.
  The agent then needs an exception.
- **The mail server's own resolver.** The check resolves names through the machine's DNS.
- **A recipient refusing mail.** Blocklists, address reputation and `4.7.x` / `5.7.x` replies show up only
  on a message, and the check sends none.
- **The agent losing its link to Zabbix.** If the agent reaches the Zabbix server over the same external
  link, a full link outage shows only as `Windows: Zabbix agent is not available`, with no second problem about egress.

## Testing the template

```sh
python3 -m pytest -q tests
```

The tests check:
- the counting formulas and trigger expressions;
- that every trigger depends on agent availability, and the "check is not collected" window;
- that no key clashes with `Windows by Zabbix agent active`;
- target list parsing by the discovery rule in node: one, three and five targets, spaces, duplicates, an
  empty list and invalid names;
- that the Russian and English versions differ only in texts.

## License

MIT. See [LICENSE](LICENSE).
