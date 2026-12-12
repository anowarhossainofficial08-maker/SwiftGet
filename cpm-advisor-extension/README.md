# CPM Country Advisor (Adsterra)

Campaign চালানোর **আগেই** জানুন কোন দেশে advertiser-রা এখন সবচেয়ে বেশি CPM দিচ্ছে। রেটগুলো আসে Adsterra-র
advertiser panel-এর Traffic Estimator থেকে, তাই এগুলো live market রেট, আপনার নিজের account-এর পুরনো data না।

## যা করে

- Adsterra advertiser panel-এ দেশভিত্তিক রেট (recommended CPM / bid) load হলে **নিজে থেকে ধরে রাখে**
- সব দেশ **বেশি থেকে কম CPM** ক্রমে সাজায় আর Tier 1–4 ভাগ করে
- **Target করার দেশ** (উপরের ২০%) আর **এড়ানোর দেশ** (নিচের ২০%) আলাদা করে দেখায়। country code এক ক্লিকে copy করা যায়
- Format (Popunder, Social Bar…) আর device (Mobile/Desktop) অনুযায়ী filter
- Auto capture কাজ না করলে **পেজ থেকে পড়ুন** বাটন, অথবা লেখা copy করে paste
- ৭ দিনের বেশি পুরনো রেট ঝাপসা দেখায়, CSV export করা যায়

## Install

1. Chrome/Edge-এ `chrome://extensions` খুলুন, তারপর **Developer mode** চালু করুন।
2. **Load unpacked** চেপে এই `cpm-advisor-extension` folder বেছে নিন।
   আগের version load করা থাকলে সেটার **⟳ Reload** চাপুন।

## ব্যবহার (৩টা ধাপ)

1. **Adsterra-র Advertiser account-এ login করুন।** Publisher account না, Advertiser account। না থাকলে ফ্রি খুলে নিন।
2. **নতুন campaign বানানোর পেজে দেশ বাছুন।** Traffic Estimator যে CPM দেখায় সেটা নিজে থেকে ধরা হয়।
   পেজের নিচে ডানে সবুজ বক্সে লেখা আসবে "✅ এই পেজ থেকে Xটা দেশের রেট পাওয়া গেছে"। campaign চালু বা টাকা দেওয়ার দরকার নেই।
3. **সবুজ বক্সের "ফলাফল দেখুন" চাপুন** (অথবা toolbar-এ extension icon)। পাবেন:
   - ✅ **এই দেশগুলো target করুন:** সবচেয়ে বেশি CPM। "Code copy" চেপে ad network-এর targeting-এ paste করুন
   - ⛔ **এগুলো বাদ দিন:** সবচেয়ে কম CPM। blacklist-এ paste করুন
   - **সব দেশ, বেশি থেকে কম** সাজানো, সাথে মান (সেরা / ভালো / মাঝারি / কম)

কয়েক ধরনের ad-এর (Popunder, Social Bar…) রেট থাকলে উপরের **"কোন ad-এর রেট দেখবেন"** থেকে বাছুন।
শুরুতে যে ad-এর সবচেয়ে বেশি দেশের রেট আছে সেটাই দেখায়, যাতে আলাদা ধরনের রেট মিশে না যায়।

রেট নিজে থেকে না এলে:
- সবুজ বক্সের **পেজ থেকে পড়ুন** চাপুন, অথবা
- রেটের লেখা copy করে dashboard-এর **✍️ হাতে রেট যোগ করুন**-এ paste করুন

**মনে রাখবেন:** এগুলো advertiser-রা যে দাম দিচ্ছে সেটা। Smartlink-এ আপনি এর একটা অংশ পান, তাই আসল আয় কম হবে।
তবে কোন দেশ বেশি দেয় সেই ক্রম একই থাকে। যে দেশে CPM বেশি সেখানে traffic কিনতেও খরচ বেশি, তাই কেনার দামও দেখে নিন।
৭ দিনের বেশি পুরনো রেট থাকলে dashboard সতর্ক করে দেয়।

## সমস্যা হলে

Advertiser panel খুলেও কোনো রেট না এলে dashboard-এর নিচে **সমস্যা হলে: ধরা পড়েনি এমন data** খুলুন।
সেখানের লেখা copy করে পাঠালে extension ঠিক করা যাবে। এতে campaign-এর তথ্য থাকতে পারে, তাই শুধু বিশ্বস্ত কাউকে পাঠাবেন।

## Privacy

Extension শুধু `adsterra.com`-এর পেজে চলে। পেজ যে data load করে সেটা শুধু পড়ে, কোনো request বদলায় না,
আর কিছুই কোথাও পাঠায় না। সব রেট আপনার browser-এর extension storage-এ থাকে।

## ঐচ্ছিক: 📊 আমার Smartlink stats tab

Campaign চালানোর পরে আপনার নিজের Smartlink-এ কোন দেশ আসলে কত দিচ্ছে দেখতে চাইলে Adsterra **Publisher** API key দিন
(Profile ▸ API), অথবা Statistics থেকে Countries অনুযায়ী CSV export করে import করুন। প্রতি দেশে traffic কেনার খরচ দিলে
লাভ/ক্ষতি আর **Scale / Bid কমান / Pause** পরামর্শ দেখায়। API key শুধু `api3.adsterra.com`-এ পাঠানো হয়।

## Test

```
node cpm-advisor-extension/tests/test_advisor.js
```
