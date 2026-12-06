# تقرير إصلاح مشكلة تحديث DyeMaster Pro

## النتيجة من سجلات جهاز Windows

السجل لا يثبت أن النسخة الجديدة بدأت ثم حدث لها rollback. التسلسل الفعلي كان:

```text
stage=backup_started
stage=aborted
update.bat: aborted before any file was changed - Backup verification failed
```

هذا يعني أن التحديث توقف قبل مرحلة `replacement_started` وقبل نسخ أي ملف جديد إلى مجلد التثبيت. لذلك بقيت النسخة القديمة، وعند تشغيلها ظهر التحديث مرة أخرى. لم يتم تشغيل الإصدار الجديد في هذه المحاولة، ولهذا لا يظهر له أثر في `startup_trace.log`.

## السبب الجذري المؤكد

الـ updater ينشئ نسخة احتياطية مؤقتة من مجلد التثبيت باستخدام `robocopy`، ثم يقارن بصمات SHA-256 للملفات بين التثبيت والنسخة الاحتياطية. التحقق فشل، فاختار updater الإيقاف الآمن قبل تغيير البرنامج.

السبب العملي الأكثر اتساقًا مع السجل هو أن ملفًا أو أكثر كان قيد القراءة/الفحص أو لم يُنسخ كاملًا أثناء إنشاء النسخة الاحتياطية، مثلما قد يحدث أثناء فحص Avast أو Defender لملفات PyInstaller. الكود القديم كان يحاول التحقق مرة واحدة فقط، ثم يحول النتيجة إلى `Backup verification failed` بدون معرفة الملف المتسبب.

يوجد أيضًا اختلاف مستقل في رقم الإصدار: الـ journal الذي أرسلته يحتوي على `version: 1.3.3`، بينما ذكرت أن Release المطلوب هو `v1.3.4`. هذا يعني أن المحاولة المسجلة نفذت ضد Release tag 1.3.3 أو أن 1.3.4 لم تكن هي `latest release` وقت تشغيل البرنامج. يجب التأكد من أن Release 1.3.4 هو الأحدث وأن داخله `DyeMasterPro.zip` الصحيح.

## التعديل المنفذ

تم تعديل النسخة المعزولة فقط في `app/updater.py` وملفات الاختبار/golden المرتبطة به:

1. إعادة محاولة إنشاء والتحقق من النسخة الاحتياطية المؤقتة حتى ثلاث مرات.
2. الانتظار بين المحاولات لإتاحة انتهاء فحص antivirus أو تحرير ملف مؤقتًا.
3. عدم حذف أو استبدال النسخة الاحتياطية المعتمدة الموجودة مسبقًا.
4. إنشاء ملف تشخيص:
   `%LOCALAPPDATA%\\DyeMasterPro\\logs\\backup_verification.txt`
5. تسجيل الملفات المفقودة أو المختلفة، أو رسالة خطأ PowerShell التفصيلية.
6. إذا فشلت المحاولات الثلاث، يظل السلوك آمنًا: إلغاء قبل الاستبدال، وعدم لمس قاعدة البيانات أو بيانات المستخدم.
7. إضافة regression test يثبت وجود retry والتشخيص في helper الناتج.

لم يتم تغيير منطق الأعمال أو قاعدة البيانات أو مسار التحديث بعد نجاح النسخة الاحتياطية.

## الاختبارات المحلية

```text
125 passed, 21 skipped
```

تم أيضًا نجاح:

- `compileall` للمشروع والاختبارات.
- اختبارات updater وtransaction وrestore وstartup handshake.
- اختبار عقد ملفات helper وPowerShell بعد تحديث golden files.

الاختبارات المتخطاة هي اختبارات Windows integration التي تتطلب Windows فعليًا (`cmd.exe`, `robocopy`, PowerShell) وتشغيل EXE حقيقي. لا يمكن إثبات ذلك من Linux sandbox.

## ما يجب تجربته على Windows

1. استخدم النسخة المضغوطة المعدلة المرفقة.
2. ابنِ Release جديدًا برقم أعلى من النسخة المثبتة، مثل `v1.3.5`، وليس `v1.3.4` إذا كان `v1.3.4` موجودًا بالفعل أو لم يعد هو الأحدث.
3. تأكد أن `DyeMasterPro.zip` يحتوي مجلد onedir كاملًا وفيه `DyeMasterPro.exe` و`_internal` و`version.txt`.
4. أثناء التحديث راقب:
   `%LOCALAPPDATA%\\DyeMasterPro\\logs\\updater.log`
5. إذا فشل التحقق مرة أخرى، أرسل:
   `%LOCALAPPDATA%\\DyeMasterPro\\logs\\backup_verification.txt`

هذه النسخة لم تُرفع إلى GitHub ولم يُنشأ لها commit، انتظارًا لتجربتك أولًا.

## إصلاح خطأ التثبيت `CreateProcess failed; code 5`

ظهر في جهاز Windows خطأ `Access is denied` عندما حاول Inno Setup تشغيل `DyeMasterPro.exe` مباشرة بعد نسخ آلاف ملفات PyInstaller. هذا التشغيل التلقائي كان يتزامن مع فحص Avast/Defender، فيفشل تشغيل البرنامج رغم أن عملية نسخ الملفات نفسها اكتملت.

تم حذف مرحلة التشغيل التلقائي من `installer.iss` بالكامل. التثبيت الآن ينتهي بدون محاولة تشغيل EXE، مع بقاء اختصارات Start وDesktop. بعد انتهاء التثبيت يجب تشغيل البرنامج يدويًا من الاختصار. هذا يمنع أن يتحول حظر مؤقت من antivirus إلى رسالة فشل من المثبت.


## تحديث معماري بعد مقارنة Planning

تم تطبيق نمط التحديث العامل في Planning على DyeMaster Pro دون نقل أي منطق أعمال. أضيف ملف `updater_main.py` مستقل وملف `DyeMasterUpdater.spec` لبناء `DyeMasterUpdater.exe` صغير يجمع `encodings` صراحةً، ولا يستورد واجهة DyeMaster أو مكتباته الكبيرة.

أصبح مسار التحديث الجديد يحمّل ZIP الكامل ويتحقق منه، ثم ينسخ `DyeMasterUpdater.exe` إلى مجلد staging ويشغّله. الـ updater المستقل ينتظر خروج التطبيق، ينشئ backup متحققًا byte-for-byte، يزامن ملفات التطبيق مع حذف الملفات القديمة، ويحافظ على مجلدات البيانات وقواعد SQLite، ثم يتحقق من التشغيل عبر health marker. عند الفشل يعيد النسخة السابقة ويتحقق منها. كما ينظف `PYTHONHOME` و`PYTHONPATH` و`PYTHONPLATLIBDIR` قبل تشغيل التطبيق، لمعالجة سبب `Failed to import encodings module` عند وجود متغيرات Python خارجية على Windows.

تم تعديل `BUILD.bat` ليبني البرنامج والـ updater المنفصل، وينسخه داخل مجلد التوزيع، وينشئ ZIP باستخدام Python `zipfile` بدل PowerShell `Compress-Archive`. وتم إبقاء `installer.iss` بتثبيت per-user وبدون `[Run]`، مع إضافة metadata فقط. ملفات BAT/PowerShell القديمة بقيت لمسار recovery الخاص بالتحديثات القديمة المعلقة، لكنها ليست مسار handoff الجديد.

اختبارات Linux الحالية: **128 passed, 21 skipped**، منها 3 اختبارات مباشرة للـ standalone updater. تم أيضًا بناء `DyeMasterUpdater.spec` بنجاح على Linux للتحقق من صلاحية spec، لكن الناتج Linux وليس Windows. لم يتم ادعاء اختبار Windows Defender/Avast أو Inno Setup أو UAC داخل بيئة Linux؛ يلزم اختبار ZIP على Windows قبل أي رفع إلى GitHub.
