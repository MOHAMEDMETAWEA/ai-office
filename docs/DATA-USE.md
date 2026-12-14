# Your data: the approved words, and the rule that keeps them true

Approved by the owner on 14 Dec 2026, both languages, as written below. This file is the source of the words: the
panel in the interface must match it, and any change to the words changes this file first.

## English (the panel)

> **Your data**
>
> **What we keep:** your account (your name and email), your office, and the work inside it - the goals you write,
> the tasks your team runs, the reports it writes, and the files you upload.
>
> **Why:** to run your office and show you its work.
>
> **Making the product better:** we may use your goals and the work they produced, with names and emails removed,
> to improve the product. We do not sell it and we do not publish it.
>
> **Deleting it:** ask us and we delete your account and everything in it, by hand, usually within two working
> days.

## Arabic (the panel)

> **بياناتك**
>
> **بنحفظ إيه:** حسابك (الاسم والإيميل)، ومكتبك، والشغل اللي جواه — الأهداف اللي بتكتبها، والمهام اللي الفريق
> بينفذها، والتقارير اللي بتتكتب، والملفات اللي بترفعها.
>
> **ليه:** عشان المكتب يشتغل ويعرضلك شغله.
>
> **تحسين المنتج:** ممكن نستخدم أهدافك والشغل اللي طلع منها، من غير الأسماء والإيميلات، عشان نحسّن المنتج. مش
> بنبيعها ومش بننشرها.
>
> **الحذف:** اطلب مننا، وهنحذف حسابك وكل اللي فيه بإيدينا، عادةً في خلال يومين شغل.

## How a customer asks for deletion

"Reply to the message you bought your office through." That is true today: every customer so far is sold by hand.
No named address is printed until an address exists that somebody actually reads; the day it does, the words gain
the address and this section says so.

## The rule that keeps the words honest

"Usually within two working days" is a commitment, not a phrase. If a deletion ever takes longer than two working
days, the fix is to make the deletion faster or to change the sentence - never to leave the sentence standing while
the practice drifts. Whoever runs the operator path is the person who keeps this true.

The operator path itself: `DELETE /api/admin/account` with the `X-Office-Admin` header holding the deployment's
`OFFICE_ADMIN_TOKEN`. It removes the account row, every session of it and every workspace it holds, and answers
with the ids it removed. That id list is what the customer is told.

## Two things deliberately not promised

- **A workspace-delete button in the interface.** `DELETE /api/company` exists and works for a signed-in owner, but
  no button has been confirmed. The line goes in when a screenshot of the button is the evidence, not before.
- **A retention period.** There is none, so the words do not name one. "We keep it for thirty days" would be a
  promise nobody implemented.

## Where it is shown

One panel, opened from the footer next to "What is verified", and one tap from the sign-in sheet so it is reachable
before an account exists. Bilingual through the same string map as the rest of the page.
