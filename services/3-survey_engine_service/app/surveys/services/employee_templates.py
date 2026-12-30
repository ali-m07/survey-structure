"""Editable employee surveys. Each entry supplies title, goal, audience,
report, next action, two ratings and a conditional follow-up (fa, en, fr).
"""

TRAINING_CONFIDENCE = (
    "تا چه حد می‌توانید این مهارت را بدون کمک در کارتان به کار ببرید؟",
    "How well can you apply this skill independently at work?",
    "Dans quelle mesure pouvez-vous utiliser cette compétence au travail sans aide ?",
)

EMPLOYEE_TEMPLATES = {
    "pulse": (
        "نبض هفتگی تیم", "تشخیص زودهنگام فشار کاری", "همه اعضای تیم در پایان هر هفته",
        "تغییر میانه هر سؤال نسبت به هفته قبل", "یک مانع پرتکرار را در برنامه هفته بعد رفع کنید",
        ("این هفته چقدر فرصت تمرکز بر کار اصلی را داشتید؟", "How much time could you devote to your main task this week?", "Combien de temps avez-vous pu consacrer à votre tâche principale cette semaine ?"),
        ("حجم کار این هفته چقدر با زمان شما متناسب بود؟", "How well did this week’s workload fit your available time?", "Dans quelle mesure la charge de travail correspondait-elle au temps disponible cette semaine ?"),
        ("حذف کدام کار به شما فرصت تمرکز می‌دهد؟", "Which task could we remove to protect your focus?", "Quelle tâche pourrions-nous supprimer pour faciliter votre concentration ?"),
    ),
    "engagement": (
        "مشارکت کارکنان", "سنجش اثرگذاری در تصمیم‌ها", "کارکنان در پایان فصل",
        "سهم امتیازهای ۴ و ۵ در هر سؤال", "نتیجه رسیدگی به پیشنهادها را با تیم مرور کنید",
        ("تا چه حد در تعیین اولویت‌های تیم نقش دارید؟", "How much influence do you have on team priorities?", "Quelle influence avez-vous sur les priorités de l’équipe ?"),
        ("چقدر از نتیجه پیشنهادهای خود باخبر می‌شوید؟", "How well are you informed about what happens to your suggestions?", "Dans quelle mesure connaissez-vous les suites données à vos suggestions ?"),
        ("در کدام تصمیم دوست دارید زودتر مشارکت کنید؟", "Which decision would you like to join earlier?", "À quelle décision aimeriez-vous participer plus tôt ?"),
    ),
    "onboarding-7": (
        "ورود به سازمان · روز ۷", "بررسی آمادگی شروع کار", "تازه‌واردان در پایان هفته اول",
        "فراوانی امتیاز زیر ۴ برای هر نیاز", "چک‌لیست دسترسی‌ها را پیش از ورود نفر بعد اصلاح کنید",
        ("چقدر به ابزارهای لازم دسترسی دارید؟", "How complete is your access to essential tools?", "Dans quelle mesure avez-vous accès aux outils nécessaires ?"),
        ("چقدر می‌دانید برای دریافت کمک به چه کسی مراجعه کنید؟", "How clear is it whom to ask for help?", "Savez-vous à qui demander de l’aide ?"),
        ("چه چیزی هنوز مانع شروع کار شماست؟", "What is still blocking your start?", "Qu’est-ce qui vous empêche encore de démarrer ?"),
    ),
    "onboarding-30": (
        "ورود به سازمان · روز ۳۰", "سنجش وضوح نقش", "کارکنان در پایان ماه اول",
        "مقایسه میانه وضوح نقش و کیفیت بازخورد", "برای ماه دوم نمونه خروجی مطلوب را مشخص کنید",
        ("تا چه حد می‌دانید از شما چه خروجی‌ای انتظار می‌رود؟", "How clear are your expected deliverables?", "Les résultats attendus de votre travail sont-ils clairs ?"),
        ("بازخورد ماه اول چقدر در بهتر شدن کارتان مؤثر بود؟", "How helpful was feedback during your first month?", "Dans quelle mesure les retours du premier mois vous ont-ils aidé ?"),
        ("برای کدام وظیفه به نمونه نیاز دارید؟", "Which task needs a worked example?", "Pour quelle tâche avez-vous besoin d’un exemple ?"),
    ),
    "onboarding-90": (
        "ورود به سازمان · روز ۹۰", "بررسی استقلال در نقش", "کارکنان در پایان سه ماه اول",
        "سهم پاسخ‌های ۴ و ۵ به تفکیک مهارت", "برای مهارت ضعیف‌تر تمرین همراه با مربی ترتیب دهید",
        ("تا چه حد وظایف اصلی را مستقل انجام می‌دهید؟", "How independently can you complete your core tasks?", "Quel est votre degré d’autonomie dans vos tâches principales ?"),
        ("چقدر در هماهنگی با تیم‌های دیگر راحت هستید؟", "How comfortable are you coordinating with other teams?", "Dans quelle mesure êtes-vous à l’aise pour collaborer avec les autres équipes ?"),
        ("کجا هنوز به همراهی مربی نیاز دارید؟", "Where do you still need mentoring?", "Sur quel point avez-vous encore besoin d’accompagnement ?"),
    ),
    "exit": (
        "تجربه خروج", "شناخت فرصت‌های حفظ نیرو", "افراد در حال ترک سازمان",
        "توزیع امتیازها و موضوعات بدون مشخصات فردی", "یک مانع رشد را در برنامه منابع انسانی قرار دهید",
        ("چقدر فرصت یادگیری در نقش خود داشتید؟", "How much opportunity did you have to learn in your role?", "Quelles possibilités aviez-vous d’apprendre dans votre poste ?"),
        ("تا چه حد مسیر پیشرفت شما روشن بود؟", "How clear was your progression path?", "Votre parcours d’évolution était-il clair ?"),
        ("چه فرصتی می‌توانست در تصمیم شما اثر بگذارد؟", "What opportunity might have influenced your decision?", "Quelle possibilité aurait pu influencer votre décision ?"),
    ),
    "candidate": (
        "تجربه داوطلب استخدام", "بررسی شفافیت جذب", "داوطلبان پس از پایان فرایند استخدام",
        "درصد امتیازهای پایین به تفکیک سؤال", "زمان‌بندی مراحل را در دعوت‌نامه بعدی روشن کنید",
        ("مراحل انتخاب از ابتدا چقدر روشن بود؟", "How clear were the selection steps at the outset?", "Les étapes de sélection étaient-elles claires dès le départ ?"),
        ("چقدر به‌موقع از وضعیت درخواست خود باخبر شدید؟", "How timely were updates on your application?", "Avez-vous reçu à temps des nouvelles de votre candidature ?"),
        ("در کدام مرحله اطلاعات بیشتری لازم داشتید؟", "At which stage did you need more information?", "À quelle étape aviez-vous besoin de plus d’informations ?"),
    ),
    "training-pre": (
        "پیش از آموزش", "ثبت نقطه شروع یادگیری", "شرکت‌کنندگان پیش از دوره",
        "میانگین سؤال اول به عنوان خط پایه گروه", "تمرین‌ها را متناسب با نیاز پرتکرار تنظیم کنید",
        TRAINING_CONFIDENCE,
        ("چقدر با مفاهیم اولیه دوره آشنا هستید؟", "How familiar are you with the course fundamentals?", "Dans quelle mesure connaissez-vous les bases du cours ?"),
        ("دوست دارید چه کاری را در دوره تمرین کنید؟", "What would you like to practise during the course?", "Que souhaitez-vous pratiquer pendant le cours ?"),
    ),
    "training-post": (
        "پس از آموزش", "بررسی انتقال یادگیری به کار", "شرکت‌کنندگان دو هفته پس از دوره",
        "تغییر میانگین گروهی سؤال اول نسبت به پیش از دوره", "برای موانع کاربرد مهارت جلسه رفع اشکال بگذارید",
        TRAINING_CONFIDENCE,
        ("تا چه حد تمرین‌های دوره به کار واقعی نزدیک بودند؟", "How closely did the exercises reflect your work?", "Dans quelle mesure les exercices reflétaient-ils votre travail ?"),
        ("چه مانعی در استفاده از آموخته‌ها داشتید؟", "What hindered applying what you learned?", "Quel obstacle avez-vous rencontré en appliquant vos acquis ?"),
    ),
    "team-safety": (
        "امنیت روانی تیم", "سنجش امکان طرح نگرانی", "اعضای تیم در یک نظرسنجی ناشناس",
        "توزیع گروهی پاسخ‌ها بدون نقل‌قول قابل شناسایی", "یک روش امن طرح مخالفت را با تیم توافق کنید",
        ("چقدر راحت می‌توانید با تصمیم گروه مخالفت کنید؟", "How comfortable are you disagreeing with a team decision?", "Dans quelle mesure êtes-vous à l’aise pour contester une décision collective ?"),
        ("چقدر می‌توانید بدون نگرانی از سرزنش درباره اشتباهات صحبت کنید؟", "How freely can you discuss mistakes without fear of blame?", "Pouvez-vous parler librement des erreurs sans crainte de reproches ?"),
        ("بدون ذکر نام، چه تغییری به بیان نگرانی کمک می‌کند؟", "Without naming anyone, what would make speaking up easier?", "Sans citer de noms, quel changement faciliterait la prise de parole ?"),
    ),
    "internal-service": (
        "رضایت از خدمات داخلی", "بررسی کیفیت رسیدگی به درخواست", "کارکنان پس از بسته شدن درخواست",
        "درصد رضایت ۴ و ۵ برای سرعت و نتیجه", "برای عامل ضعیف‌تر هدف بهبود ماهانه تعیین کنید",
        ("از سرعت رسیدگی چقدر راضی بودید؟", "How satisfied were you with response speed?", "Quel est votre degré de satisfaction quant au délai de réponse ?"),
        ("راه‌حل ارائه‌شده تا چه حد مشکل را رفع کرد؟", "How well did the solution address your problem?", "Dans quelle mesure la solution a-t-elle résolu votre problème ?"),
        ("چه تغییری پیگیری درخواست را ساده‌تر می‌کند؟", "What would simplify following up on your request?", "Qu’est-ce qui simplifierait le suivi de votre demande ?"),
    ),
    "event-review": (
        "ارزیابی رویداد سازمانی", "بررسی ارزش محتوای رویداد", "حاضران پس از رویداد",
        "مقایسه میانه کاربرد محتوا و فرصت تعامل", "زمان‌بندی رویداد بعد را متناسب با پیشنهادها تنظیم کنید",
        ("محتوای رویداد چقدر برای کار شما کاربرد داشت؟", "How useful was the event content for your work?", "Le contenu de l’événement vous a-t-il été utile au travail ?"),
        ("تا چه حد فرصت طرح پرسش داشتید؟", "How much opportunity did you have to ask questions?", "Dans quelle mesure avez-vous pu poser vos questions ?"),
        ("برای رویداد بعد چه بخشی را تغییر دهیم؟", "Which part should we change next time?", "Quelle partie devrions-nous modifier la prochaine fois ?"),
    ),
}
