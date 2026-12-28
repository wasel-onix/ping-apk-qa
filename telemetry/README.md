# موديول الرصد داخل تطبيق Ping (نسخة ٦٩١)

سكربت واحد self-contained بيضيف الرصد لشجرة apktool المفكوكة. مفيش اعتماد على أي حاجة تانية.

```
python3 ping_telemetry_apply.py /path/to/dec<vc>
java -jar apktool.jar b /path/to/dec<vc> -o out.apk
```

## اللي بيتغير بالظبط

**٣ ملفات جديدة** في `smali_classes6/app/ping/`:

| الملف | وظيفته |
|---|---|
| `Ev.smali` | مسجل الأحداث: طابور في الذاكرة (ConcurrentLinkedQueue، سقف ٤٠٠)، خيط واحد خلفي كل **٤٥ ثانية**، دفعة عند الخروج للخلفية، outbox على القرص عند الفشل |
| `Ev$Life.smali` | `ActivityLifecycleCallbacks`: فتح/غلق كل شاشة بالاسم ومدة البقاء |
| `EvNet.smali` | `okhttp3.Interceptor`: كل طلب شبكة بكوده ومدته، والاستعلامات (query) متشالة من الـURL |

**٣ hooks** (سطر واحد لكل واحد):

1. `PingApp.onCreate` → `Ev.init(p0)` **بعد** `UpdBoot571.start(...)` و**قبل** `invoke-super`. السكربت بيرفض يشتغل لو `UpdBoot571;->start` مش موجود، عشان ترتيب مسار النجاة ميتغيّرش بالغلط.
2. `Supa.<clinit>` → `addInterceptor(new EvNet())` على `OkHttpClient.Builder` قبل `build()`. hook واحد = كل الشبكة.
3. `VersionReport.uncaught(Throwable)` → `Ev.err(t)` في أول الميثود، فالكراش بيدخل نفس الطابور قبل ما يتكتب الملف.

**٦٠٨ هاندلر ضغط** آليًا: كل ميثود `(...)V` آخر باراميتر فيها `Landroid/view/View;` — يعني كل `onClick` وكل لامبدا R8 — بيتحطلها `invoke-static/range {pN .. pN}, Lapp/ping/Ev;->tap(Landroid/view/View;)V` في أولها. الـrange مستخدم عشان أي ميثود فيها أكتر من ١٦ ريجستر.

## قواعد ثابتة

- **صفر شغل على مسار الفتح:** `Ev.init` بيسجل `ctx` و`UUID` للجلسة و`registerActivityLifecycleCallbacks` وبس — مفيش قرص ولا شبكة ولا Thread. الخيط الخلفي بيتولد عند **أول حدث**، والـ`SharedPreferences` والـ`PackageManager` و`SessionStore` كلهم على الخيط الخلفي.
- **ممنوع محتوى رسائل:** الحقول المسجلة: `kind` (`screen`/`tap`/`net`/`error`/`app`)، `screen`، `target`، `action`، `result`، `dur_ms`، `extra` (فيه `vid` رقم الريسورس بس). مفيش نص رسالة ولا رقم هاتف ولا اسم.
- **الـURL بيتقص عند `?`** عشان أي توكن في query ميتسجلش.
- **رسالة الاستثناء مش بتتسجل** — كلاس الاستثناء بس (أول ٩٦ حرف).
- **idempotent:** السكربت بيتعرف على الـhooks الموجودة ومش بيكررها. الـ٦٠٨ مش بيتكرروا كمان (بيتشيك على وجود سطر `Ev;->tap` في الميثود).

## الخادم

- جدول `public.app_events` في Supabase (lamma) + فهرس على `(at desc)` و`(kind, at)` و`(install_id, at)`.
- سياسة إدخال `anon, authenticated` مع `with check (true)` — الإدخال شغال من غير تسجيل دخول، عشان الرصد يشتغل حتى قبل ما المستخدم يعمل حساب.
- `check` constraints على أطوال الحقول.
- views للقراءة العامة **مجمّعة** بس: `app_live_stat`, `app_live_minute`, `app_live_recent`, `app_live_screens`, `app_live_taps`, `app_live_net`, `app_live_errors`, `app_live_versions`. مفيش `install_id` ولا `user_id` ولا `session_id` في أي view.
- اللوحة: https://ping-live.pages.dev

## التحقق قبل الدمج

- شغّلت السكربت على شجرة **٦٨٦** مفكوكة من جديد، والناتج طلع **مطابق بايت-بايت** للشجرة اللي بنيت منها ٦٩١ (كل مجلدات الـsmali + الملفات التلاتة).
- ٦٩١ اتبنى واتوقّع واتشغّل على QA api30 + api36.
- الـAPK: `https://qa-ping-691.pages.dev/ping-691.apk` · sha256 `20895a39b8272b5a731b2e988dbc697dffb871cbc443fe2c22079699d963c239` · 21,371,352 بايت · نفس توقيع ٦٨٦ (`CN=Ping`، sha256 `d1841c03…`).

## سجل الإصلاحات

**تشغيل QA الأول على ٦٩١ فشل — والسبب كان في الموديول نفسه، مش في التطبيق.**

```
java.lang.VerifyError: Verifier rejected class app.ping.Ev:
  java.lang.String app.ping.Ev.outRead(): [0xFFFFFFFF] wide register index out of range (5+1 >= 6)
	at app.ping.Ev.tap(Unknown Source:0)
	at app.ping.MainActivity.show(Unknown Source:0)
```

`outRead()` كان `.locals 6` وفيه `const-wide/32 v5` — الأمر الواسع بيكتب `v5` و`v6`، و`v6` مش موجود. الـsmali بيتبني عادي، والـ**verifier** هو اللي بيرفض الكلاس وقت أول استخدام (مش وقت التثبيت) ⇒ التطبيق بيفتح ويقع.

الإصلاح: `.locals 8` والثابت في `v6`.

**قاعدة إجبارية لأي حد يعدّل في الموديول:** بعد أي تعديل، السكربت نفسه بيشغّل `check_wide()` وبيرفض يخلص لو فيه أمر واسع بيعدّي حدود الريجسترات. متشيلهاش. أي VerifyError تاني هيبقى نفس الغلطة.
