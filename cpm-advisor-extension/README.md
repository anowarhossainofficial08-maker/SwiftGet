# CPM Country Advisor (Adsterra Smartlink)

Adsterra Smartlink-এ traffic পাঠিয়ে কাজ করলে এই Chrome/Edge extension আপনার **নিজের real data** দেখে বলে দেয়:

- **কোন দেশে CPM সবচেয়ে বেশি**: এই দেশগুলোই campaign-এ target করবেন
- **প্রতি দেশে কত পর্যন্ত bid করা যায় (Max bid)**: এর বেশি দামে traffic কিনলে আপনার টার্গেট লাভ থাকবে না
- **কোন দেশ বাদ দেওয়া উচিত**: CPM খুব কম, অথবা খরচ বাদ দিলে ক্ষতি হচ্ছে
- **CPM বাড়ছে না কমছে**: আগের সমান সময়ের সাথে তুলনা করে দেখায়
- আপনি প্রতি দেশে traffic কিনতে কত খরচ করছেন সেটা দিলে **আসল লাভ/ক্ষতি আর ROI** দেখায়, আর বলে দেয় কোন দেশে
  **Scale করুন / Bid কমান / Pause করুন**

target আর blacklist তালিকার country code (যেমন `US,CA,AU,GB`) এক ক্লিকে copy করে ad network-এর targeting-এ paste করা যায়।

## Install

1. Chrome/Edge-এ `chrome://extensions` খুলুন, উপরে ডানে **Developer mode** চালু করুন।
2. **Load unpacked** চেপে এই `cpm-advisor-extension` folder-টা বেছে নিন।
3. toolbar-এ extension-এর icon-এ ক্লিক করলে dashboard খুলবে।

## ব্যবহার

1. Adsterra publisher panel ▸ **Profile ▸ API** থেকে API token বানিয়ে dashboard-এ paste করুন।
   সময় বেছে **Adsterra থেকে আনুন** চাপুন।
   API কাজ না করলে Adsterra-র Statistics পেজে **Countries** দিয়ে group করে CSV export করুন, আর **CSV import করুন** দিয়ে দিন।
2. **কমপক্ষে কত impression**: এর কম traffic-এর দেশকে ভরসা করা হয় না। ৩০০ impression-এ $১৩ CPM দেখালেও সেটা ভাগ্যের ব্যাপার হতে পারে,
   তাই সেই দেশের CPM গড়ের দিকে টেনে "ঠিক করা CPM" হিসাব করা হয়। ranking এই ঠিক করা CPM দিয়েই হয়।
3. **টার্গেট profit margin**: ধরুন ৩০% দিলেন, তাহলে Max bid = ঠিক করা CPM × ০.৭।
4. টেবিলের **আপনার খরচ /1000** কলামে প্রতি ১০০০ visit কিনতে কত $ লাগছে সেটা দিন (CPC হলে CPC × ১০০০)।

API key, খরচ আর settings শুধু আপনার browser-এর extension storage-এ থাকে। key শুধু `api3.adsterra.com`-এ পাঠানো হয়।

## খেয়াল রাখবেন

- হিসাবটা ধরে নেয় যে Smartlink-এ প্রতিটা visit মোটামুটি একটা impression। আপনার source-এ bot বা ভুয়া traffic থাকলে
  Adsterra সেটা গোনে না, তাই খরচ অনুযায়ী আসল লাভ আরো কম হবে।
- আজকের data Adsterra পরে একটু বদলাতে পারে।
- Adsterra নিয়মে bot traffic, auto-refresh বা জোর করে redirect নিষেধ, এতে account ban হতে পারে। tool-টা কেবল আসল traffic কোথা থেকে কেনা লাভজনক সেটা বের করতে সাহায্য করে।

## Test

```
node cpm-advisor-extension/tests/test_advisor.js
```
