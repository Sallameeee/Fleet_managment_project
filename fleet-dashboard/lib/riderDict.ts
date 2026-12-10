// Strings of the "Parents app" / "Students app" settings tab. Merged into
// lib/dict.ts. Keys ending in .school / .uni are the module's own wording:
// the two modules never share a sentence that names their riders.

export const riderDict: Record<string, { en: string; ar: string }> = {
  "settings.tabRiders.school": { en: "Parents app", ar: "تطبيق أولياء الأمور" },
  "settings.tabRiders.uni": { en: "Students app", ar: "تطبيق الطلاب" },

  "rs.intro.school": {
    en: "What parents see and receive in the app. These rules are applied on the server, for every phone.",
    ar: "ما يراه أولياء الأمور وما يصلهم في التطبيق. تُطبَّق هذه القواعد على الخادم، لكل الهواتف.",
  },
  "rs.intro.uni": {
    en: "What students see and receive in the app. These rules are applied on the server, for every phone.",
    ar: "ما يراه الطلاب وما يصلهم في التطبيق. تُطبَّق هذه القواعد على الخادم، لكل الهواتف.",
  },
  "rs.notReady": {
    en: "These settings are not set up on the server yet. The safe defaults below are in effect.",
    ar: "لم تُفعَّل هذه الإعدادات على الخادم بعد. الإعدادات الآمنة أدناه هي المطبَّقة حاليًا.",
  },
  "rs.recommended": { en: "Recommended", ar: "موصى به" },

  // which buses
  "rs.vis.title": { en: "Buses on the map", ar: "الحافلات على الخريطة" },
  "rs.vis.help.school": {
    en: "A parent always sees their own children's buses. Choose whether they may see other buses too.",
    ar: "يرى وليّ الأمر حافلات أبنائه دائمًا. اختر هل يمكنه رؤية حافلات أخرى أيضًا.",
  },
  "rs.vis.help.uni": {
    en: "A student always sees the bus of their own line. Choose whether they may see other buses too.",
    ar: "يرى الطالب حافلة خطّه دائمًا. اختر هل يمكنه رؤية حافلات أخرى أيضًا.",
  },
  "rs.vis.own.school": { en: "Only their children's buses", ar: "حافلات أبنائه فقط" },
  "rs.vis.own.uni": { en: "Only their own bus", ar: "حافلته فقط" },
  "rs.vis.ownHelp": { en: "No other bus appears on the map.", ar: "لا تظهر أي حافلة أخرى على الخريطة." },
  "rs.vis.nearby.school": { en: "Their children's buses and buses near their stops", ar: "حافلات أبنائه والحافلات القريبة من محطاتهم" },
  "rs.vis.nearby.uni": { en: "Their own bus and buses near their stop", ar: "حافلته والحافلات القريبة من محطته" },
  "rs.vis.nearbyHelp": {
    en: "Other buses appear only within {km} km of the rider's stop. The phone's own location is never used.",
    ar: "تظهر الحافلات الأخرى ضمن {km} كم من محطة الراكب فقط. لا يُستخدم موقع الهاتف مطلقًا.",
  },
  "rs.vis.all": { en: "Every running bus", ar: "كل الحافلات العاملة" },
  "rs.vis.allHelp.school": {
    en: "Every bus with a running trip appears as a number and a dot. Its route and stops stay hidden.",
    ar: "تظهر كل حافلة لها رحلة جارية برقمها ونقطة على الخريطة. يبقى مسارها ومحطاتها مخفية.",
  },
  "rs.vis.allHelp.uni": {
    en: "Every bus with a running trip appears with its number and line, so a student can catch another bus.",
    ar: "تظهر كل حافلة لها رحلة جارية برقمها وخطّها، ليتمكن الطالب من اللحاق بحافلة أخرى.",
  },
  "rs.vis.always": {
    en: "Always: a bus is shown only while its trip is running. A parked bus, a depot or a driver's home is never shown.",
    ar: "دائمًا: تظهر الحافلة أثناء رحلتها الجارية فقط. لا يظهر أبدًا مكان حافلة متوقفة أو الجراج أو منزل السائق.",
  },

  // privacy
  "rs.priv.title": { en: "Privacy", ar: "الخصوصية" },
  "rs.priv.stops": { en: "Show the other stops of the route", ar: "إظهار باقي محطات المسار" },
  "rs.priv.stopsHelp.school": {
    en: "Off: a parent sees their child's stop and the two ends of the route. Other stops are other families' homes.",
    ar: "عند الإيقاف: يرى وليّ الأمر محطة ابنه وبداية المسار ونهايته فقط. المحطات الأخرى هي منازل أسر أخرى.",
  },
  "rs.priv.stopsHelp.uni": {
    en: "On: students see every pick-up point of the line, with its time.",
    ar: "عند التشغيل: يرى الطلاب كل نقاط الركوب على الخط مع مواعيدها.",
  },
  "rs.priv.supPhone": { en: "Show the supervisor's phone number", ar: "إظهار رقم هاتف المشرف" },
  "rs.priv.supPhoneHelp": {
    en: "Parents can call the supervisor on the bus. The supervisor's name is always shown.",
    ar: "يستطيع وليّ الأمر الاتصال بمشرف الحافلة. اسم المشرف يظهر دائمًا.",
  },
  "rs.priv.drvName": { en: "Show the driver's first name", ar: "إظهار الاسم الأول للسائق" },
  "rs.priv.drvNameHelp": { en: "Only the first name, never the full name.", ar: "الاسم الأول فقط، وليس الاسم الكامل." },
  "rs.priv.drvPhone": { en: "Show the driver's phone number", ar: "إظهار رقم هاتف السائق" },
  "rs.priv.drvPhoneHelp": {
    en: "Off is safer: a driver should not take calls while driving. Riders can call the office number instead.",
    ar: "الإيقاف أكثر أمانًا: لا ينبغي أن يتلقى السائق مكالمات أثناء القيادة. يمكن للركاب الاتصال برقم الإدارة.",
  },
  "rs.priv.never": {
    en: "Never shown to riders: plate numbers, other riders' names, speed and driving alerts.",
    ar: "لا يظهر للركاب أبدًا: أرقام اللوحات، وأسماء الركاب الآخرين، والسرعة وتنبيهات القيادة.",
  },

  // language
  "rs.lang.title": { en: "Language", ar: "اللغة" },
  "rs.lang.help": {
    en: "The language the app opens in for a rider who has not chosen one. Every rider can switch at any time.",
    ar: "اللغة التي يفتح بها التطبيق لمن لم يختر لغة بعد. يستطيع كل راكب تغييرها في أي وقت.",
  },
  "rs.lang.auto": { en: "Follow the phone's language", ar: "حسب لغة الهاتف" },
  "rs.lang.ar": { en: "Arabic", ar: "العربية" },
  "rs.lang.en": { en: "English", ar: "الإنجليزية" },

  // student choice (University only)
  "rs.choice.title": { en: "Line and stop", ar: "الخط والمحطة" },
  "rs.choice.help": {
    en: "What a student may choose in the app without asking the transport office.",
    ar: "ما يمكن للطالب اختياره في التطبيق دون الرجوع إلى مكتب النقل.",
  },
  "rs.choice.none": { en: "Nothing: the office sets the line and the stop", ar: "لا شيء: المكتب يحدد الخط والمحطة" },
  "rs.choice.stop": { en: "Their stop on the line the office gave them", ar: "محطته على الخط الذي حدده المكتب" },
  "rs.choice.route_and_stop": { en: "Their line and their stop", ar: "الخط والمحطة معًا" },

  // notifications
  "rs.ntf.title": { en: "Automatic notifications", ar: "الإشعارات التلقائية" },
  "rs.ntf.help.school": {
    en: "Each one is sent once per trip, in the parent's language. A parent can switch off the ones they do not want, except a cancelled trip and your own messages.",
    ar: "يُرسَل كل إشعار مرة واحدة لكل رحلة، بلغة وليّ الأمر. يستطيع وليّ الأمر إيقاف ما لا يريده، عدا إلغاء الرحلة ورسائل الإدارة.",
  },
  "rs.ntf.help.uni": {
    en: "Each one is sent once per trip, in the student's language. A student can switch off the ones they do not want, except a cancelled trip and your own messages.",
    ar: "يُرسَل كل إشعار مرة واحدة لكل رحلة، بلغة الطالب. يستطيع الطالب إيقاف ما لا يريده، عدا إلغاء الرحلة ورسائل الإدارة.",
  },
  "rs.ntf.started": { en: "The bus has set off", ar: "انطلاق الحافلة" },
  "rs.ntf.startedHelp": { en: "With the planned time at the rider's stop, and a note when the bus is not the usual one.", ar: "مع الموعد المخطط عند محطة الراكب، وتنبيه إذا كانت الحافلة غير المعتادة." },
  "rs.ntf.approaching": { en: "The bus is approaching the stop", ar: "اقتراب الحافلة من المحطة" },
  "rs.ntf.approachingHelp": { en: "The rider chooses how early: 5, 10 or 15 minutes, or 1 to 3 stops before.", ar: "يختار الراكب التوقيت: قبل ٥ أو ١٠ أو ١٥ دقيقة، أو قبل محطة إلى ٣ محطات." },
  "rs.ntf.arrived": { en: "The bus is at the stop", ar: "وصول الحافلة إلى المحطة" },
  "rs.ntf.arrivedHelp": { en: "When the bus really stops at the rider's stop.", ar: "عند توقف الحافلة فعليًا عند محطة الراكب." },
  "rs.ntf.late": { en: "The bus is running late", ar: "تأخر الحافلة" },
  "rs.ntf.lateHelp": { en: "Once per trip, only when the delay is real and beyond the on-time window, with the new time.", ar: "مرة واحدة لكل رحلة، عند تأخر حقيقي يتجاوز هامش الالتزام بالموعد فقط، مع الموعد الجديد." },
  "rs.ntf.attendance": { en: "Boarded or did not board", ar: "ركوب الطالب أو غيابه" },
  "rs.ntf.attendanceHelp": { en: "When the supervisor marks the child on the bus or absent.", ar: "عند تسجيل المشرف ركوب الطفل أو غيابه." },
  "rs.ntf.cancelled": { en: "The trip was cancelled", ar: "إلغاء الرحلة" },
  "rs.ntf.cancelledHelp": { en: "When the office cancels a running trip.", ar: "عند إلغاء الإدارة رحلة جارية." },
  "rs.ntf.office": { en: "Your messages from the Alerts page", ar: "رسائلكم من صفحة التنبيهات" },
  "rs.ntf.officeHelp": { en: "The delay message you send to a route's riders also reaches their inbox.", ar: "رسالة التأخير التي ترسلونها لركاب مسار تصل أيضًا إلى صندوق إشعاراتهم." },
  "rs.ntf.push": {
    en: "Notifications appear inside the app today. They will also ring on the phone once mobile push (Firebase) is configured.",
    ar: "تظهر الإشعارات داخل التطبيق حاليًا. وستصل إلى الهاتف كإشعار فوري بعد إعداد الإشعارات الفورية (Firebase).",
  },

  "rs.reset": { en: "Use the recommended settings", ar: "استخدام الإعدادات الموصى بها" },
  "rs.updated": { en: "Last changed {when} by {who}", ar: "آخر تعديل {when} بواسطة {who}" },
};
