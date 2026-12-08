# لو الـ antivirus حجز DyeMaster Pro / If an antivirus holds the app

## اللي حصل عندك (Avast CyberCapture)
رسالة Avast: **"Hmm... This needs a closer look — We've sent DyeMasterPro.exe to our Threat Labs"**
و `Detected by: CyberCapture`. دي **مش اكتشاف فيروس**. CyberCapture بيحجز أي ملف تنفيذي *جديد/نادر*
(مالوش سمعة عند Avast) ويبعته للتحليل، وبيفضل يحجبه لحد ما التحليل يخلص (ساعات).
وخلال الحجز Windows بيطلّع: `Windows cannot access the specified device, path, or file`.
Microsoft Defender على جهازك مسجّلش أي تهديد (الأوامر رجعت فاضية).

## ليه بيتكرر
كل إصدار جديد = ملف بـ hash جديد = "نادر" عند الـ antivirus من تاني. ده طبيعي لأي برنامج PyInstaller
غير موقّع رقمياً. مفيش تعديل في الكود يضمن إن أي antivirus يعدّيه فوراً؛ اللي بيقلل المشكلة:

1. **توقيع رقمي حقيقي (Authenticode)** للـ installer والـ exe — الحل الوحيد الدائم (شهادة Code Signing
   مدفوعة أو خدمة توقيع؛ التوفر والتكلفة بيختلفوا حسب الدولة). *ده غير موجود في الكود حالياً.*
2. **إبلاغ الـ antivirus قبل نشر كل إصدار** (الطريقة العملية بدون تكلفة):
   - ابني الإصدار بالـ CI ونزّل الـ artifact `windows-dyemaster-release` **قبل** ما تعمل Release.
   - ارفع `DyeMasterPro_Setup-<version>.exe` (وممكن الـ exe) على:
     - Avast: https://www.avast.com/false-positive-file-form.php
     - Microsoft: https://www.microsoft.com/wdsi/filesubmission
     - (اختياري) https://www.virustotal.com لمعرفة أي محركات بتشتبه.
   - انتظر السماح، بعدين انشر الـ Release. السماح بيبقى على الـ hash للجميع.
3. الـ exe فيه معلومات إصدار (اسم المنتج/الإصدار) من الـ release tag، وخيار "Launch" في الـ installer
   بقى **غير مفعّل افتراضياً** عشان البرنامج ما يشتغلش في نفس لحظة كتابة آلاف الملفات.

## على جهاز عليه Avast دلوقتي
- انتظر انتهاء التحليل (بعض ساعات) ثم شغّل البرنامج.
- أو في Avast: Menu ← Settings ← General ← Exceptions ← Add exception ← اختار فولدر
  `%LOCALAPPDATA%\Programs\DyeMaster Pro`.
- **التحديث التلقائي**: لو الـ antivirus حجز النسخة الجديدة، المحدّث بيرجّع النسخة القديمة الشغّالة
  (rollback) بدل ما يسيب البرنامج مقفول.

## أوامر تشخيص Microsoft Defender (PowerShell)
```powershell
Get-MpThreatDetection | Select-Object -Last 5 | Format-List ThreatID,InitialDetectionTime,ActionSuccess,Resources
Get-MpThreat | Select-Object -Last 5 | Format-List ThreatName,SeverityID,IsActive
```

## التحديث رجع للنسخة القديمة (rollback) / Update rolled back
1. البرنامج دلوقتي **بيقولك السبب** في رسالة "Update not installed" أول ما يفتح بعد الـ rollback،
   والسبب كمان محفوظ في `%LOCALAPPDATA%\DyeMasterPro\logs\updater.log`.
2. لو السبب "exited or was blocked": غالباً الـ antivirus حجز النسخة الجديدة (hash جديد) — ابعت الـ installer/الـ exe
   للـ antivirus **قبل** نشر الـ Release (القسم فوق)، أو استنى انتهاء التحليل.
3. لو السبب غير واضح: دوس مرتين على `tools\collect_update_diagnostics.bat` (الشباك بيفضل مفتوح) وابعت الملف
   `DyeMaster_update_diagnostics.txt` من سطح المكتب. أو افتح `%LOCALAPPDATA%\DyeMasterPro\logs\updater.log` بالـ Notepad.
4. المحدّث بيستنى النسخة الجديدة لحد دقيقتين لو لسه شغّالة (بداية بطيئة أثناء فحص الـ antivirus)، وبيرجّع
   فوراً (بعد ~10 ثواني) لو العملية اتقفلت أو اتحجبت.

## رسالة `CreateProcess failed; code 5. Access is denied` في آخر التثبيت
دي رسالة Inno Setup لما يحاول يشغّل `DyeMasterPro.exe` وWindows (غالباً الـ antivirus) رافض يسلّم الملف.
الـ installer دلوقتي **بيستنى (حتى 30 ثانية) لحد ما يقدر يقرأ الـ exe فعلاً** قبل ما يعرض خيار التشغيل. لو لسه محجوب
بيظهر لك شرح واضح بدل الخطأ، والبرنامج يتفتح بعدين من Start menu. التثبيت نفسه والبيانات مبتتغيّرش.
الدليل في سجل التثبيت (`/LOG=`): السطر `Executable readable after installation` أو `Executable NOT readable ...`.
