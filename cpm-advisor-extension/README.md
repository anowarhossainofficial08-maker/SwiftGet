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

## ব্যবহার

1. Adsterra-তে একটা **Advertiser** account খুলে login করুন। এটা publisher account থেকে আলাদা।
2. নতুন campaign বানানোর পেজে যান, format আর দেশ বেছে Traffic Estimator / recommended CPM দেখুন।
   campaign save বা চালু করার দরকার নেই।
3. পেজের নিচে ডানে সবুজ **CPM Advisor** বক্সে দেখাবে কতগুলো রেট ধরা হলো।
   - বক্সে কিছু না এলে **পেজ থেকে পড়ুন** চাপুন। পেজের লেখা থেকে দেশ আর দাম পড়ে নেবে।
   - তাতেও না হলে রেটের লেখা copy করে dashboard-এর **লেখা paste করে যোগ করুন** বক্সে দিন।
4. Toolbar-এ extension icon চাপলে dashboard খুলবে, **🌍 Global CPM** tab-এ ranking দেখবেন।
   Adsterra tab খোলা থাকলে নতুন রেট সাথে সাথে dashboard-এ চলে আসে।

**এগুলো advertiser-দের দাম।** Publisher হিসেবে Smartlink-এ আপনি এর একটা অংশ পান, তাই আসল আয় কম হবে।
তবে কোন দেশ বেশি দেয় সেই ক্রম একই থাকে। যে দেশে CPM বেশি সেখানে traffic কিনতেও খরচ বেশি,
তাই traffic source-এ ওই দেশের দাম দেখে তারপর সিদ্ধান্ত নিন।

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
