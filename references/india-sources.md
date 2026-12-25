# India market sources (`--market in`)

Checked 2026-12-12 by reading the source, the documentation or the live API. Recheck before teaching; these change.

## Used by the kit

| Source | What the kit uses | Access | Status |
|---|---|---|---|
| MoSPI open API, PLFS (`api.mospi.gov.in/api/plfs/...`) | Unemployment rate, labour force participation, average regular wage/salaried earnings, all-India and by state, latest calendar year | Keyless HTTPS GET, certificate checking on, standard library only | **Verified live.** Responses recorded in `tests/fixtures/plfs/` |
| eSankhyiki MCP server (`https://mcp.mospi.gov.in/`, source https://github.com/nso-india/esankhyiki-mcp) | Not called by the scripts. Its swagger (`swagger/swagger_user_plfs.yaml`) is the parameter reference `jobdata/plfs.py` was built from. Four tools in order: `list_datasets`, `get_indicators`, `get_metadata`, `get_data` | Streamable HTTP, no key. MIT licence | Verified from source (commit 725217e) |
| Your saved India postings, and public Greenhouse, Lever and Ashby boards | Skill demand for the role (postings rank the O*NET skill list) | Keyless | Unchanged from the US kit |

Why the scripts call the API and not the MCP server: the kit is standard-library Python with nothing to install, and the
API is plain GET. An MCP client would add a dependency (FastMCP or the MCP SDK), a session handshake and async code, for
the same data. The MCP server is the better tool for exploring MoSPI data in conversation:
`claude mcp add esankhyiki-mcp --transport http https://mcp.mospi.gov.in/`.

## What PLFS can and can't answer (from the swagger, confirmed live)

- Annual indicators: 1 LFPR, 2 WPR, 3 UR, 4 distribution of workers, 6 average regular wage/salaried earnings (₹/month),
  7 casual wage (₹/day), 8 self-employment earnings (₹/month). Code 5 is withdrawn.
- Periods: calendar years `PLFS 2022` to `PLFS 2025`, Agriculture Years 2017-18 to 2023-24. Quarterly from 2018
  (22 states plus all-India). Monthly from April 2025, all-India only.
- Geography: all-India and 36 states and union territories. **No city or district figures.** A city selects its state.
- Occupation: indicator 4 has an NCO-2015 breakdown (all-India only in calendar years). **Earnings are not split by
  occupation**, so PLFS can't give a salary for a software engineer, in any city.
- Each table is published under one activity status. Checked live: in calendar years the 15+ rates and earnings are
  under current weekly status (CWS), and youth (15-29) unemployment is under usual status (PS+SS) only. Every report
  row names its status.
- PLFS numbers states its own way (Karnataka 13, Uttar Pradesh 29; not Census codes). The kit matches states by name
  against the live filter list on every run and stores no codes.
- "No data" comes back as HTTP 200 with an empty list. The kit treats it as a failed pull and stops; it is never a zero.
- Invalid parameters return HTTP 500.

## Looked at and not used (yet)

| Source | Finding | Why not now |
|---|---|---|
| NCO-2015 (National Classification of Occupations), DGE | Official PDFs (https://dge.gov.in/dge/sites/default/files/2022-07/National_Classification_of_Occupations_Vol_I-2015.pdf). No official machine-readable file found; a community CSV exists | It has codes and descriptions but no skills or technologies per occupation, which is what the scorers need. Candidate for a later NCO lookup |
| National Career Service (NCS) | No public vacancy API. data.gov.in's NCS vacancy resource says its API doesn't exist (https://data.gov.in/resource/state-wise-number-vacancies-mobilised-through-national-career-service-ncs-portal-15-11) | Nothing keyless to call |
| LinkedIn Jobs | Job Posting API is closed to new partners (https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview) | Keyed and partner-only, against METHOD.md |
| Naukri, Indeed India, Foundit, Instahyre, Wellfound, Cutshort, Hirist, iimjobs | No public, keyless job API confirmed | METHOD.md excludes keyed sources; the kit never scrapes |
| Dice | Reported to run a public MCP server (https://mcp.dice.com/mcp); not verified here, and its listings are mostly US | A question for a later US change, not India |
| NSQF / National Qualifications Register, Skill India Digital Hub | Not yet checked | Later |

## Offer template (`templates/offer-matrix-in.md`)

| Claim | Source | What it says |
|---|---|---|
| Gratuity: 5 years of continuous service, except fixed-term staff, who get it pro rata after 1 year | Code on Social Security, 2020, Section 53, as described in PIB Backgrounder *Code on Social Security, 2020: Towards Universal and Inclusive Social Protection* (22 Nov 2025) https://www.pib.gov.in/PressReleasePage.aspx?PRID=2192795 | "Under Section 53 of the code, the Government has redcued the eligibility requirement for gratuity for Fixed Term Employees (FTEs) from five years to one year. In case where the employee completes one year of continuous service, gratuity shall be applicable on proportionate basis." (spelling as published). Read 2026-12-25 |

## Posting freshness

A posting on a job site can outlive the role. `scripts/posting_check.py` asks the company's own Greenhouse, Lever or Ashby
board whether each job is still listed; any other link is marked "check by hand" on the company's careers page.
