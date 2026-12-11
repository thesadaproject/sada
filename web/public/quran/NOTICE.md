# Qur'an text

The Uthmani text in `1.json` to `114.json` is from the **Tanzil Project**, <https://tanzil.net>.
It is derived through the reference of [Tilawa](https://github.com/yazinsai/tilawa)
(`@tilawa/core` `assets/ref-v3.json`, MIT; "Tanzil Uthmani via quran-transcript 0.6.4"), so that
Tilawa's 1-based word index `word` is `ayahs[ayah - 1][word - 1]`.

Each word is reproduced verbatim from that reference. What the reference does not carry, and so these
files do not either: pause (waqf) signs, rub el hizb and sajdah signs, and the unnumbered basmala that
precedes surahs 2 to 114.

    Tanzil Quran Text
    Copyright (C) 2007-2021 Tanzil Project
    License: Creative Commons Attribution 3.0

    This copy of the Quran text is carefully produced, highly verified and continuously monitored
    by a group of specialists in Tanzil Project.

    TERMS OF USE:
    - Permission is granted to copy and distribute verbatim copies of this text,
      but CHANGING IT IS NOT ALLOWED.
    - This Quran text can be used in any website or application, provided that its source
      (Tanzil Project) is clearly indicated, and a link is made to tanzil.net to enable users
      to keep track of changes.
    - This copyright notice shall be included in all verbatim copies of the text, and shall be
      reproduced appropriately in all files derived from or containing substantial portion of
      this text.

Terms: <https://tanzil.net/docs/text_license>

Surah names come from `sada/surahs.py`.
