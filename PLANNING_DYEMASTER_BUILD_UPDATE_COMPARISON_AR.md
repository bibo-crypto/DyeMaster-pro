# مقارنة منظومة البناء والتثبيت والتحديث

## الخلاصة التنفيذية

المشكلة الأساسية في DyeMaster Pro ليست أن Inno Setup يقوم بتشغيل البرنامج بعد التثبيت؛ هذا الجزء أُزيل بالفعل. الفرق الأهم مع Planning هو معمارية التحديث نفسها:

- **Planning** يستخدم `PlanningUpdater.exe` صغيرًا ومستقلًا عن التطبيق.
- التطبيق ينزّل حزمة الإصدار، يتحقق منها، ثم يشغّل نسخة staged من `PlanningUpdater.exe`.
- updater المستقل ينتظر خروج التطبيق، ينشئ نسخة احتياطية مُتحققًا منها، ينسخ شجرة البرنامج، يتحقق من الملفات، يشغّل النسخة الجديدة، وينتظر health marker صريحًا.
- **DyeMaster الحالي** ينشئ ملفات BAT وPowerShell ويشغّل `cmd.exe` و`robocopy/xcopy` وPowerShell في مسار التحديث. المنطق يحاول حماية البيانات والـ rollback، لكنه يرفع تعقيد السلوك الذي تراه برامج الحماية، وقد يفشل في مرحلة backup verification قبل الوصول إلى الاستبدال.

## مقارنة البناء

### Planning

- يستخدم `venv\\Scripts\\python.exe` بمسار كامل بدل `activate.bat` و`pip.exe`.
- يبني `main.spec` و`updater.spec` صراحةً من مكان `build.bat`.
- يبقي `build\\` ليستفيد PyInstaller من cache، ويحذف `dist\\` بالكامل لتجنب ملفات قديمة.
- يبني التطبيق و`PlanningUpdater.exe` منفصلًا.
- ينسخ updater إلى مجلد التطبيق، ويضع `version.txt` و`icon.ico` بجانب التطبيق.
- يزيل قواعد البيانات ومجلدات runtime من الحزمة النهائية.
- ينشئ ZIP كاملًا من محتوى مجلد التطبيق، ثم يشغّل أداة تحقق من وجود runtime Python وملفات updater الأساسية.

### DyeMaster الحالي

- يعتمد على تفعيل venv، ثم يستدعي `pyinstaller` من البيئة النشطة.
- يحذف `build\\` و`dist\\` في كل بناء.
- يبني `DyeMasterPro.spec` فقط، ولا يوجد updater EXE مستقل.
- ينشئ ZIP عبر PowerShell `Compress-Archive` مع `ExecutionPolicy Bypass`.
- يضع منطق التحديث والـ rollback داخل التطبيق، ثم يولّد BAT وPowerShell وقت التحديث.

### الإجراء المناسب

سيتم اعتماد نمط Planning في نقاط البناء القابلة للنقل فقط:

1. استخدام مسارات Python وPyInstaller المطلقة من مجلد المشروع.
2. إضافة `DyeMasterUpdater.exe` مستقل مبني من spec منفصل.
3. نسخ updater المستقل إلى مجلد `dist\\DyeMasterPro` والتحقق من وجوده.
4. إنشاء ZIP كامل من مجلد التطبيق بعد إزالة بيانات التشغيل.
5. استبدال ضغط PowerShell في build بأداة Python/zipfile لتقليل الاعتماد غير الضروري على PowerShell.

لن يتم نقل أي parser أو واجهة أو قاعدة بيانات أو منطق إنتاج من Planning.

## مقارنة PyInstaller

### نقاط Planning المفيدة

- `onedir` و`upx=False` و`console=False`.
- version resource للبرنامج ولـ updater مع Publisher/Product metadata.
- `updater.spec` يجمع `encodings` صراحةً، وهي نقطة مهمة لمنع خطأ `Failed to import encodings module`.
- updater المستقل يستبعد الحزم الكبيرة غير اللازمة.

### DyeMaster الحالي

- هو أيضًا `onedir` و`upx=False` و`console=False`، وهذه نقاط جيدة ويجب الحفاظ عليها.
- لديه version resource للتطبيق.
- لا يملك spec مستقلًا للـ updater، ولذلك لا توجد حزمة صغيرة مستقلة تجمع `encodings` وتعمل خارج التطبيق.

### الإجراء المناسب

- الحفاظ على `DyeMasterPro.spec` دون تغيير منطق التطبيق أو hidden imports الحالية إلا ما يلزم للتغليف.
- إضافة `DyeMasterUpdater.spec` مستقل يجمع `encodings`، ويستخدم `console=False` و`upx=False` وversion resource مستقل.
- التحقق من وجود `_internal\\python3*.dll` و`base_library.zip` في ZIP قبل بدء أي تحديث.

## مقارنة installer.iss

### Planning

يستخدم:

- `PrivilegesRequired=lowest`.
- تثبيت per-user داخل `%LOCALAPPDATA%\\Programs`.
- Publisher وContact وSupport/Updates metadata.
- version metadata داخل الملف التنفيذي.
- `[Run]` لتشغيل التطبيق بعد التثبيت.
- يستبعد بيانات runtime وقواعد البيانات من مصدر التثبيت.

### DyeMaster الحالي

- يستخدم per-user و`PrivilegesRequired=lowest` بالفعل.
- تم حذف `[Run]` عمدًا بعد ظهور فشل `CreateProcess` أثناء فحص antivirus.
- ينسخ مجلد onedir كاملًا، ولا ينقل بيانات المستخدم من release.
- metadata أقل اكتمالًا من Planning.

### الإجراء المناسب

- لا إعادة `[Run]` في هذه المرحلة، لأن المستخدم واجه حظرًا حقيقيًا على تشغيل EXE بعد التثبيت.
- إضافة metadata الثابتة المفيدة: Publisher، Contact، Support URL، Updates URL، Company/Product/Description version info.
- الحفاظ على استبعاد بيانات المستخدم، وعدم إضافة أي PowerShell أو Defender exclusions أو استثناءات antivirus.

## مقارنة التحديث

### Planning

تدفق التحديث:

1. اكتشاف release tag.
2. تنزيل ZIP كامل.
3. تحقق من ZIP ووجود EXE و`python3*.dll` و`base_library.zip` وupdater.
4. نسخ `PlanningUpdater.exe` إلى مجلد staging.
5. تشغيل النسخة staged، وليس النسخة المثبتة المقفولة.
6. انتظار خروج التطبيق.
7. إنشاء backup والتحقق byte-for-byte.
8. مزامنة شجرة التطبيق وإزالة الملفات القديمة مع الاحتفاظ ببيانات المستخدم.
9. التحقق من الملفات المثبتة.
10. كتابة version ثم تشغيل التطبيق وانتظار health marker.
11. rollback مُتحقق منه عند الفشل.
12. تنظيف ZIP بعد النجاح فقط.

ويتم تشغيل التطبيق بعد التحديث مع حذف `PYTHONHOME` و`PYTHONPATH` و`PYTHONPLATLIBDIR` من البيئة، وهي حماية مباشرة من خطأ `Failed to import encodings module`.

### DyeMaster الحالي

يمتلك بالفعل اختبارات وحماية مهمة:

- SHA-256 للحزمة.
- منع ZIP traversal وsymlink وduplicate paths.
- journal وtransaction lock وrecovery.
- backup manifest وretry حتى ثلاث مرات.
- الحفاظ على SQLite ومجلدات البيانات.
- rollback ومحاولة تشغيل الإصدار السابق.

لكن نقطة التنفيذ تعتمد على:

- `cmd.exe` وBAT.
- PowerShell scripts مولدة وقت التشغيل.
- `robocopy` و`xcopy` و`fc`.
- استدعاءات تشغيل قد تُفسر كسلوك عالي الحساسية لدى بعض برامج الحماية.

## ما سيتم تغييره

1. إضافة `updater_main.py` خاص بـ DyeMaster، مستقل وخفيف، يحمل فقط منطق تحديث عام خاص باسم DyeMaster ومساراته.
2. إضافة `DyeMasterUpdater.spec` مع `collect_submodules('encodings')` وversion resource.
3. تعديل `app/updater.py` ليظل مسؤولًا عن واجهة المستخدم والتنزيل والتحقق، ثم يسلّم التنفيذ إلى updater المستقل.
4. نقل النسخ والتحقق والـ rollback الأساسي إلى updater المستقل باستخدام Python file APIs، بدل توليد BAT/PowerShell لكل تحديث.
5. تشغيل نسخة staged من updater، بحيث لا يحاول updater المثبت استبدال نفسه.
6. تنظيف متغيرات Python الخارجية عند تشغيل DyeMaster بعد التحديث.
7. الحفاظ على `app/update_transaction.py` كطبقة توافق وبيانات المستخدم، وعدم تغيير قاعدة SQLite أو business logic.
8. إضافة اختبارات regression للحزمة، updater المستقل، البيانات، rollback، البيئة، ونسخة staged.
9. تعديل BUILD.bat لإنشاء updater وZIP كامل والتحقق منه.
10. إبقاء installer بلا `[Run]` في هذه المرحلة، مع تحسين metadata فقط.

## ما لن يتم تغييره

- parsers والحسابات والتقارير وواجهات DyeMaster.
- schema أو مكان قاعدة SQLite.
- بيانات المستخدم ومجلدات backups/logs/settings.
- Authenticode أو شراء شهادة.
- Defender exclusions أو تعطيل antivirus.
- رفع GitHub أو commit قبل اختبار المستخدم للنسخة ZIP.

## حدود الاختبار

اختبارات Linux تستطيع التحقق من منطق الملفات، ZIP، manifest، rollback، حماية المسارات، وبيئة التشغيل بشكل معزول. لكنها لا تثبت:

- سلوك Windows Defender/Avast الحقيقي.
- UAC وShellExecuteW.
- قفل EXE أثناء التشغيل.
- shortcut وInno Setup الفعليين.

لذلك بعد تجهيز ZIP سيظل اختبار التثبيت والتحديث النهائي على Windows مطلوبًا من المستخدم أو Windows CI.
