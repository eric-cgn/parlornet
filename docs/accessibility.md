# Accessibility

ParlorNet is a free game server that one person runs in the United States, and its players come from the United States, the United Kingdom and the European Union. This page says which accessibility laws could reach a server like that, what the plain web pages do about accessibility, what was tested on December 2, 2026, what is still open, and where ParlorNet Play stands.

## Which laws could reach the service

| Law | Does it reach a free hobby server? | What it would ask for | Confidence |
|---|---|---|---|
| ADA Title III (United States) | Probably not. It covers places of public accommodation, and courts disagree on whether a website is one. | Equal access. It sets no technical standard. | Medium |
| ADA Title II web rule | No. It covers state and local governments only. | WCAG 2.1 level AA. | High |
| Section 508 | No. It covers what federal agencies build, buy and use. | WCAG 2.0 level AA. | High |
| Equality Act 2010 (United Kingdom) | Possibly, for players in Great Britain. It covers services to the public whether or not they cost anything. | Reasonable adjustments. It sets no technical standard. | Low |
| European Accessibility Act | No. A game server is not one of its listed services, and it exempts microenterprises. | The standard EN 301 549. | High |

**ADA Title III.** [Title III](https://www.law.cornell.edu/uscode/text/42/12182) bans discrimination in places of public accommodation, and [42 U.S.C. 12181(7)](https://www.law.cornell.edu/uscode/text/42/12181) lists twelve kinds of them. Courts split on websites. The Ninth Circuit asks for a link to a physical place (Robles v. Domino's Pizza, 913 F.3d 898, 2019). The Eleventh Circuit held in April 2021 that a website alone is not a place, and then vacated that opinion as moot on December 28, 2021 ([Gil v. Winn-Dixie](https://law.justia.com/cases/federal/appellate-courts/ca11/17-13467/17-13467-2021-12-28.html)). The Justice Department's [guidance of March 18, 2022](https://www.ada.gov/resources/web-guidance/) says the ADA covers what businesses offer on the web. It names WCAG and the Section 508 standards as helpful and sets no standard of its own. ParlorNet has no physical place, sells nothing and has one operator, so the Ninth Circuit's rule would keep it out. Other circuits were not read here, so a suit in one of them is not ruled out. A private plaintiff under the federal law gets a court order and legal fees, not damages. State laws were not researched.

**ADA Title II.** The [Justice Department's rule of April 2024](https://www.ada.gov/resources/2024-03-08-web-rule/) makes state and local governments meet WCAG 2.1 level AA. An [interim final rule of April 20, 2026](https://www.govinfo.gov/content/pkg/FR-2026-04-20/html/2026-07663.htm) moved its dates back by a year. It does not touch private operators.

**Section 508.** [Section 508 of the Rehabilitation Act](https://www.section508.gov/manage/laws-and-policies) binds federal agencies. The [Revised 508 Standards](https://www.section508.gov/develop/applicability-conformance/) point to WCAG 2.0 level AA and line up with EN 301 549. A private operator that sells nothing to an agency is outside it.

**Equality Act 2010.** [Section 29](https://www.legislation.gov.uk/ukpga/2010/15/section/29) covers a person who provides a service to the public "for payment or not" and gives that person the duty to make reasonable adjustments. The duty looks ahead, so a provider has to think about disabled people before one of them complains ([Services Code, chapter 7](https://www.equalityhumanrights.com/guidance/codes-practice/code-practice-services-public-functions-and-associations/chapter-seven)). What is reasonable depends on cost and the provider's resources, and a one-person free server has few of either. Whether a British court would reach a provider in the United States was not researched, which is why the confidence is low.

**European Accessibility Act.** [Directive 2019/882](https://www.legislation.gov.uk/eudr/2019/882/article/2) has applied since June 28, 2025. Article 2(2) lists the services it covers: electronic communications, access to audiovisual media, passenger transport, consumer banking, e-books and e-commerce. A free game server is none of them. The nearest is e-commerce, which Article 3(30) defines as a service at a distance that ends in a consumer contract, and ParlorNet sells nothing. Article 4(5) also exempts [microenterprises](https://www.legislation.gov.uk/eudr/2019/882/article/4) that provide services, and Article 3(23) defines one as an enterprise with fewer than 10 people and a turnover or balance sheet of at most 2 million euros. National laws that carry the directive into each country were not read.

**EN 301 549 and WCAG.** These are standards and not laws. EN 301 549 version 3.2.1 takes its web rules from WCAG 2.1 levels A and AA ([European Commission](https://digital-strategy.ec.europa.eu/en/policies/web-accessibility-directive-standards-and-harmonisation)). That page covers the Web Accessibility Directive for public bodies. A reference for the Accessibility Act was not found. WCAG 2.2 is the current W3C version and adds to 2.1. This page tests against 2.1 level AA.

**Result.** No law found clearly requires ParlorNet to be accessible. The ADA and the Equality Act are the two that could. Both ask for access and neither names a standard, so WCAG 2.1 level AA is a fair measure of effort. Because none of these laws clearly applies, no accessibility statement page was added.

## What the plain pages already do

The plain web pages are ParlorNet's accessible interface. They are the ones that were tested, and they are the default basic interface of every parlor. They are HTML 3.2 so that old browsers can use them, and they add only a few attributes that a screen reader and a keyboard need ([web sites](site.md)). Every page has a language and a title, one first heading, labels on form fields, alt text on pictures, header cells on data tables, and links that say where they go. The pages have no style sheets, so the browser draws its own focus ring and a person's own colors and text size work. Nothing plays sound or moves on its own, and the pages that reload themselves have a link that stops it.

The footer of every page links to the report form, unless the operator turned that link off, so a person who meets a problem can report it from wherever they are. The form is a few labeled fields and a checkbox, "This may be illegal", which has its own label like every other field. A person can send it with the keyboard alone.

## What was tested

On December 2, 2026 axe-core 4.14.1 ran in Chromium against 88 pages from a test server. The pages cover every kind of page the server makes: signed out and signed in, the lobby, a table of each of the ten games, profiles, the report form, the sign-in and sign-up steps, error pages, the leaderboard and a terms page. A second script read the same pages with scripts off for the language, titles, headings, alt text, header cells, focus rings, and width at 320 pixels (reflow) and at 640 pixels (200 percent zoom). The 17 public pages of the live server also went through axe-core.

| Check | Before | After |
|---|---|---|
| axe-core violations of WCAG 2.1 A and AA | 1 rule, the one-minute refresh of the leaderboard, on 3 pages | The same |
| Pages without a language, a title or one first heading | 0 | 0 |
| Pictures and map areas without alt text | 0 | 0 |
| Skipped heading levels | 0 | 0 |
| Pages with a link, button or field that shows no focus ring | 0 | 0 |
| Name, email and password boxes with no purpose for the browser (1.3.5) | 2 | 1 |
| Pages that scroll sideways at 320 pixels | 23 of 88 | 23 of 88 |
| Pages that scroll sideways at 200 percent zoom | 0 | 0 |

Two rules axe-core calls best practice, a main landmark and all content inside landmarks, fail on every page. They are not part of WCAG 2.1 level AA.

The change made the email step of the sign-up say that its box takes an email address, so a browser can fill it in (success criterion 1.3.5). The server's own sign-up asks for an email address there. The box for the password that the email carries is left as it was, because it is a one-time password and WCAG has no purpose for it. The live public pages gave the same axe-core results as the test server.

## Known gaps

- **The leaderboard reloads itself every minute.** It is meant for a screen at an event. A link near the top, "Stop refreshing this page", turns that off, and the choice stays. That meets WCAG 2.2.1, and axe-core still reports the refresh.
- **No landmarks.** The pages use headings to move around, which is enough for 2.4.1, and the HTML 3.2 rule keeps out the elements that make landmarks.
- **23 of 88 pages scroll sideways at 320 pixels.** They hold a board picture, a table of game data, a rack of tiles or the message of the day, which is laid out in fixed columns. WCAG 1.4.10 excepts pictures, data tables and games.
- **Boards are pictures.** Each has alt text and a text list of what is on it, and the moves have text links or boxes, so nothing needs a mouse. Server-side image maps show up in axe-core as "needs review" for that reason.
- **Not tested.** No person used a screen reader, voice control or a switch on any page. The colors inside board pictures were not measured again. The sign-up and sign-in flows were not driven through a real mail server.

## ParlorNet Play

Play draws on a canvas in the browser, and it is not offered as accessible. The owner decided on December 2, 2026 not to make Play accessible, because making a canvas program meet accessibility standards is very complex. The plain web pages are the accessible version, and a screen reader user is directed to them. The first thing the keyboard reaches in Play, and the first thing a screen reader hears, is a link to the plain web pages ([modern client](modern-client.md#how-it-is-served)).

Play has three calls that give a screen reader something to read, `pf_say`, `pf_label` and `pf_mirror` ([platform.md](https://github.com/eric-cgn/parlornet-opengl/blob/main/docs/platform.md) in the Play repository). The web build implements all three. This was checked by running release v0.5.2 in Chromium with the server's own pages and reading what the page exposed.

- The canvas has a role and a name that changes with the screen, "ParlorNet Play. Sign in." and then "ParlorNet Play. The lobby."
- A live region says "Signed in as ann" after a sign-in and says the name of the button that Tab reaches.
- A hidden list copies the widgets of the screen, 5 on the sign-in screen and 27 in the lobby. Each one is a button with a name, and the checkboxes and links have roles and states.
- The canvas draws a visible focus ring, and focus stays on the canvas while Tab moves the program's own focus.
- The page has a language and a title, and axe-core finds only the best-practice landmark rule on it.
