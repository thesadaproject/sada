"""More sentences known by heart, with a proposed French and where the Arabic comes from. Data only.

NOT CONNECTED: they may only be given to a matcher that wants every word. With one that tolerates a few letters, « la
véracité mène à la piété » is shown as « le mensonge mène à la perversité »: the two halves of that hadith differ by
three words, and so do « le bien » and « le mal » in the invocations. Connecting them is one line in `formulas.py`:

    SENTENCES |= {arabic: french for arabic, french, _source in SAYINGS}

NEEDS REVIEW: every French text here is a proposal, not yet read by a person qualified in religious sciences, except the
pieces of verses, which are cut from the published translation (Hamidullah). `source` names the collection and the number
of the hadith, "after" when a khutba says it in slightly different words; "usage" is a customary wording with no single
source. Long hadiths are given in the pieces a speaker says in one breath.
"""

from __future__ import annotations

REVIEWED = False  # by a qualified person; to be changed by them only

#: (Arabic as it is said, proposed French, source)
SAYINGS: tuple[tuple[str, str, str], ...] = (
    # pieces of verses said for themselves: the whole verse would show what was not said
    ("من يهده الله فهو المهتد ومن يضلل فلن تجد له وليا مرشدا",
     "Celui qu'Allah guide, c'est lui le bien-guidé. Et quiconque Il égare, tu ne trouveras alors pour lui aucun allié "
     "pour le mettre sur la bonne voie.", "Coran 18:17"),
    ("ربنا آتنا في الدنيا حسنة وفي الآخرة حسنة وقنا عذاب النار",
     "Seigneur! Accorde nous belle part ici-bas, et belle part aussi dans l'au-delà; et protège-nous du châtiment du "
     "Feu!", "Coran 2:201"),
    ("وابتغ فيما آتاك الله الدار الآخرة",
     "Et recherche à travers ce qu'Allah t'a donné, la Demeure dernière.", "Coran 28:77"),
    ("ولا تنس نصيبك من الدنيا وأحسن كما أحسن الله إليك",
     "Et n'oublie pas ta part en cette vie. Et sois bienfaisant comme Allah a été bienfaisant envers toi.",
     "Coran 28:77"),
    ("ولا تبغ الفساد في الأرض", "Et ne recherche pas la corruption sur terre.", "Coran 28:77"),
    # opening
    ("وحده لا شريك له له الملك وله الحمد وهو على كل شيء قدير",
     "Seul, sans associé. À Lui la royauté, à Lui la louange, et Il est capable de toute chose.", "Bukhari 844"),
    ("له الملك وله الحمد يحيي ويميت وهو على كل شيء قدير",
     "À Lui la royauté, à Lui la louange ; Il donne la vie et donne la mort, et Il est capable de toute chose.",
     "Tirmidhi 3474"),
    ("وأشهد أن محمدا عبده ورسوله وصفيه من خلقه وحبيبه",
     "J'atteste que Muhammad est Son serviteur et Son messager, l'élu de Ses créatures et Son bien-aimé.", "usage"),
    ("وأشهد أن محمدا عبده ورسوله وصفيه من خلقه وخليله",
     "J'atteste que Muhammad est Son serviteur et Son messager, l'élu de Ses créatures et Son ami intime.", "usage"),
    ("إن الحمد لله نحمده تعالى ونستهديه ونسترشده",
     "Louange à Allah : nous Le louons, nous Lui demandons de nous guider et de nous montrer la voie droite.", "usage"),
    ("أدى الأمانة ونصح الأمة وكشف الغمة",
     "Il s'est acquitté du dépôt, a conseillé sincèrement la communauté et dissipé la détresse.", "usage"),
    ("أدى الرسالة ونصح الأمة وكشف الله به الغمة",
     "Il a transmis le message, conseillé sincèrement la communauté, et par lui Allah a dissipé la détresse.", "usage"),
    ("وجاهد في الله حق جهاده حتى أتاه اليقين",
     "Il a lutté pour Allah comme il se doit, jusqu'à ce que la mort lui vienne.", "usage"),
    ("فإن أصدق الحديث كلام الله", "La parole la plus véridique est la parole d'Allah.", "usage"),
    ("وخير الهدي هدي محمد صلوات ربي وسلامه عليه", "La meilleure guidée est celle de Muhammad ﷺ.", "after Muslim 867"),
    ("وخير الهدي هدي محمد صلوات ربه وسلامه عليه", "La meilleure guidée est celle de Muhammad ﷺ.",
     "after Muslim 867"),
    ("والعاقبة للمتقين ولا عدوان إلا على الظالمين",
     "L'issue heureuse est à ceux qui craignent Allah, et il n'y a d'hostilité que contre les injustes.", "usage"),
    ("الحمد لله والصلاة والسلام على رسول الله",
     "Louange à Allah, et que la prière et la paix soient sur le Messager d'Allah.", "usage"),
    ("والصلاة والسلام على رسول الله وعلى آله وصحبه ومن والاه",
     "Que la prière et la paix soient sur le Messager d'Allah, sa famille, ses compagnons et ses alliés.", "usage"),
    ("وعلى آله وصحبه والتابعين بإحسان إلى يوم الدين",
     "ainsi que sur sa famille, ses compagnons et ceux qui les suivent dans le bien jusqu'au Jour de la rétribution.",
     "usage"),
    ("السلام عليكم ورحمة الله وبركاته",
     "Que la paix, la miséricorde et les bénédictions d'Allah soient sur vous.", "usage"),
    ("لا حول ولا قوة إلا بالله", "Il n'y a de force ni de puissance que par Allah.", "Bukhari 6384"),
    # prayer upon the Prophet
    ("اللهم صل على محمد وعلى آل محمد كما صليت على إبراهيم وعلى آل إبراهيم",
     "Ô Allah, prie sur Muhammad et sur la famille de Muhammad, comme Tu as prié sur Ibrahim et sur la famille "
     "d'Ibrahim.", "Bukhari 3370"),
    ("اللهم بارك على محمد وعلى آل محمد كما باركت على إبراهيم وعلى آل إبراهيم",
     "Ô Allah, bénis Muhammad et la famille de Muhammad, comme Tu as béni Ibrahim et la famille d'Ibrahim.",
     "Bukhari 3370"),
    ("في العالمين إنك حميد مجيد", "dans tout l'univers. Tu es, certes, digne de louange et de gloire.", "Muslim 405"),
    ("وارض اللهم عن الخلفاء الراشدين", "Ô Allah, agrée les califes bien guidés.", "usage"),
    ("وعن الصحابة أجمعين والتابعين لهم بإحسان إلى يوم الدين",
     "ainsi que tous les compagnons et ceux qui les ont suivis dans le bien, jusqu'au Jour de la rétribution.", "usage"),
    # hadiths
    ("إن الصدق يهدي إلى البر وإن البر يهدي إلى الجنة",
     "La véracité mène à la piété, et la piété mène au Paradis.", "Bukhari 6094"),
    ("ولا يزال الرجل يصدق ويتحرى الصدق حتى يكتب عند الله صديقا",
     "L'homme ne cesse d'être véridique et de rechercher la véracité, jusqu'à être inscrit auprès d'Allah comme "
     "véridique.", "Muslim 2607"),
    ("وإن الكذب يهدي إلى الفجور وإن الفجور يهدي إلى النار",
     "Et le mensonge mène à la perversité, et la perversité mène au Feu.", "Bukhari 6094"),
    ("ولا يزال الرجل يكذب ويتحرى الكذب حتى يكتب عند الله كذابا",
     "L'homme ne cesse de mentir et de rechercher le mensonge, jusqu'à être inscrit auprès d'Allah comme grand "
     "menteur.", "Muslim 2607"),
    ("ولا يزال الرجل يكذب ويتحرى الكذب", "L'homme ne cesse de mentir et de rechercher le mensonge…", "Muslim 2607"),
    ("الكيس من دان نفسه وعمل لما بعد الموت",
     "L'homme avisé est celui qui se demande des comptes et œuvre pour l'après-mort.",
     "Tirmidhi 2459 (authenticity discussed)"),
    ("من دان نفسه وعمل لما بعد الموت",
     "… celui qui se demande des comptes et œuvre pour l'après-mort.", "Tirmidhi 2459 (authenticity discussed)"),
    ("والعاجز من أتبع نفسه هواها وتمنى على الله الأماني",
     "L'incapable est celui qui laisse son âme suivre ses passions et se berce de vains espoirs au sujet d'Allah.",
     "Tirmidhi 2459 (authenticity discussed)"),
    ("مثل ما بعثني الله به من الهدى والعلم كمثل الغيث الكثير أصاب أرضا",
     "La guidée et la science avec lesquelles Allah m'a envoyé sont à l'image d'une pluie abondante tombée sur une "
     "terre.", "Bukhari 79"),
    ("فكان منها نقية قبلت الماء فأنبتت الكلأ والعشب الكثير",
     "Une partie, fertile, a absorbé l'eau et a fait pousser une herbe abondante.", "Bukhari 79"),
    ("وكانت منها أجادب أمسكت الماء فنفع الله بها الناس فشربوا وسقوا وزرعوا",
     "Une autre, aride, a retenu l'eau, et Allah en a fait profiter les gens : ils ont bu, abreuvé et cultivé.",
     "Bukhari 79"),
    ("أمسكت الماء فنفع الله بها الناس فشربوا وسقوا وزرعوا",
     "a retenu l'eau, et Allah en a fait profiter les gens : ils ont bu, abreuvé et cultivé.", "Bukhari 79"),
    ("إنما هي قيعان لا تمسك ماء ولا تنبت كلأ",
     "Ce ne sont que des étendues plates qui ne retiennent pas l'eau et ne font pas pousser d'herbe.", "Bukhari 79"),
    ("فذلك مثل من فقه في دين الله ونفعه ما بعثني الله به فعلم وعلم",
     "Voilà l'image de celui qui a compris la religion d'Allah et a tiré profit de ce avec quoi Allah m'a envoyé : il "
     "a appris et il a enseigné.", "Bukhari 79"),
    ("ومثل من لم يرفع بذلك رأسا ولم يقبل هدى الله الذي أرسلت به",
     "et l'image de celui qui n'y a prêté aucune attention et n'a pas accepté la guidée d'Allah avec laquelle j'ai été "
     "envoyé.", "Bukhari 79"),
    ("من حسن إسلام المرء تركه ما لا يعنيه",
     "Délaisser ce qui ne le regarde pas fait partie du bon islam de l'homme.", "Tirmidhi 2317"),
    ("خيركم من تعلم القرآن وعلمه",
     "Le meilleur d'entre vous est celui qui apprend le Coran et l'enseigne.", "Bukhari 5027"),
    ("خيركم خيركم لأهله وأنا خيركم لأهلي",
     "Le meilleur d'entre vous est le meilleur envers sa famille, et je suis le meilleur d'entre vous envers la "
     "mienne.", "Tirmidhi 3895"),
    ("يسروا ولا تعسروا وبشروا ولا تنفروا",
     "Facilitez et ne rendez pas difficile ; annoncez la bonne nouvelle et ne faites pas fuir.", "Bukhari 69"),
    ("من صلى علي صلاة صلى الله عليه بها عشرا",
     "Celui qui prie sur moi une fois, Allah prie sur lui dix fois en retour.", "Muslim 384"),
    ("إذا مات الإنسان انقطع عنه عمله إلا من ثلاثة",
     "Lorsque l'homme meurt, ses œuvres s'interrompent, sauf trois.", "Muslim 1631"),
    ("من صام رمضان إيمانا واحتسابا غفر له ما تقدم من ذنبه",
     "Celui qui jeûne le Ramadan avec foi et en espérant la récompense, ses péchés passés lui sont pardonnés.",
     "Bukhari 38"),
    ("إن الله لا ينظر إلى صوركم وأموالكم ولكن ينظر إلى قلوبكم وأعمالكم",
     "Allah ne regarde ni votre apparence ni vos biens, mais Il regarde vos cœurs et vos œuvres.", "Muslim 2564"),
    ("كل المسلم على المسلم حرام دمه وماله وعرضه",
     "Tout du musulman est sacré pour le musulman : son sang, ses biens et son honneur.", "Muslim 2564"),
    ("إذا حدث كذب وإذا وعد أخلف وإذا اؤتمن خان",
     "quand il parle, il ment ; quand il promet, il manque à sa parole ; quand on lui fait confiance, il trahit.",
     "Bukhari 33"),
    ("آية المنافق ثلاث", "Les signes de l'hypocrite sont trois :", "Bukhari 33"),
    ("مثل المؤمنين في توادهم وتراحمهم وتعاطفهم مثل الجسد",
     "Les croyants, dans l'affection, la miséricorde et la compassion qu'ils se portent, sont comme un seul corps :",
     "Muslim 2586"),
    ("إذا اشتكى منه عضو تداعى له سائر الجسد بالسهر والحمى",
     "quand un membre souffre, tout le corps lui répond par l'insomnie et la fièvre.", "Muslim 2586"),
    ("ومن سلك طريقا يلتمس فيه علما سهل الله له به طريقا إلى الجنة",
     "Celui qui emprunte un chemin à la recherche d'une science, Allah lui facilite par là un chemin vers le Paradis.",
     "Muslim 2699"),
    ("ما نقصت صدقة من مال", "Aucune aumône n'a jamais diminué un bien.", "Muslim 2588"),
    ("ارحموا من في الأرض يرحمكم من في السماء",
     "Soyez miséricordieux envers ceux qui sont sur la terre, Celui qui est au ciel vous fera miséricorde.",
     "Tirmidhi 1924"),
    # invocations
    ("اللهم اجعل لنا من كل هم فرجا ومن كل ضيق مخرجا",
     "Ô Allah, accorde-nous un soulagement à tout souci et une issue à toute gêne,", "usage"),
    ("ومن كل بلاء عافية", "et, de toute épreuve, le salut.", "usage"),
    ("اللهم إنا نسألك من الخير كله عاجله وآجله ما علمنا منه وما لم نعلم",
     "Ô Allah, nous Te demandons tout le bien, proche et lointain, celui que nous connaissons et celui que nous "
     "ignorons.", "Ibn Majah 3846"),
    ("اللهم نسألك من الخير كله عاجله وآجله ما علمنا منه وما لم نعلم",
     "Ô Allah, nous Te demandons tout le bien, proche et lointain, celui que nous connaissons et celui que nous "
     "ignorons.", "after Ibn Majah 3846"),
    ("ونعوذ بك من الشر كله عاجله وآجله ما علمنا منه وما لم نعلم",
     "Et nous cherchons refuge auprès de Toi contre tout le mal, proche et lointain, celui que nous connaissons et "
     "celui que nous ignorons.", "Ibn Majah 3846"),
    ("اللهم إنا نسألك الجنة وما قرب إليها من قول أو عمل",
     "Ô Allah, nous Te demandons le Paradis et toute parole ou action qui en rapproche.", "Ibn Majah 3846"),
    ("ونعوذ بك من النار وما قرب إليها من قول أو عمل",
     "Et nous cherchons refuge auprès de Toi contre le Feu et contre toute parole ou action qui en rapproche.",
     "Ibn Majah 3846"),
    ("يا حي يا قيوم برحمتك نستغيث",
     "Ô Vivant, ô Toi qui subsistes par Toi-même, c'est Ta miséricorde que nous implorons.", "Tirmidhi 3524"),
    ("أصلح لنا شأننا كله ولا تكلنا إلى أنفسنا طرفة عين",
     "Améliore toute notre situation et ne nous laisse pas à nous-mêmes, ne serait-ce qu'un clin d'œil.",
     "after Abu Dawud 5090"),
    ("اللهم اكفنا بحلالك عن حرامك وأغننا بفضلك عمن سواك",
     "Ô Allah, fais que ce que Tu as permis nous suffise et nous passe de ce que Tu as interdit, et que Ta grâce nous "
     "dispense de tout autre que Toi.", "Tirmidhi 3563"),
    ("اللهم اكفنا بحلالك عن حرامك",
     "Ô Allah, fais que ce que Tu as permis nous suffise et nous passe de ce que Tu as interdit.", "Tirmidhi 3563"),
    ("وأغننا بفضلك عمن سواك", "Et que Ta grâce nous dispense de tout autre que Toi.", "Tirmidhi 3563"),
    ("ووفقنا لما تحب وترضى", "Et guide-nous vers ce que Tu aimes et agrées.", "usage"),
)  # fmt: skip
