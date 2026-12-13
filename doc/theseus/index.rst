.. SPDX-License-Identifier: GPL-2.0-or-later
.. Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>

Exynos Theseus
==============

Exynos Theseus runs current Android on Samsung Exynos 4 phones while leaving
Samsung's boot chain (iROM, the boot loaders, PARAM, EFS, MODEM) untouched,
so that Download mode always works.  Samsung's boot loader loads this U-Boot
in place of a Linux kernel; U-Boot then boots Android or Linux from the
microSD card or from the internal eMMC.

Several of these phones carry eMMC chips with firmware bugs that can destroy
the chip on erase commands, and their storage holds data that cannot be
recreated (the radio calibration in EFS, the boot loaders).  The changes in
this tree therefore make U-Boot unable to write to storage, apart from one
sector that Android's A/B boot needs, and check that at build time.

.. toctree::
   :maxdepth: 2

   options
   devices
   building

Source
------

This tree is U-Boot ``v2026.07-rc4`` with the postmarketOS patches for the
Exynos 4 phones and the Exynos Theseus changes on top:

* upstream ``v2026.07-rc4`` (commit ``1296a428c67c``);
* eight commits by Henrik Grimler from the ``exynos4-mainline`` U-Boot tree
  on gitlab.com, tag ``v2026.07-rc4-exynos4-i9100_(trats-mod)``
  (tag object ``b29cfe59``, commit ``3a61c7f85803``).  This is the source of
  postmarketOS's ``u-boot-samsung-i9100`` package (pmaports commit
  ``d5edae73``), which adds no patches of its own; the archive it downloads
  has sha512 ``5045f7dbfb8db6ba...`` and the same contents as the tag;
* the Exynos Theseus commits: one change per commit, every safety feature a
  Kconfig option (:doc:`options`), every device a defconfig
  (:doc:`devices`).

The branch is ``theseus-v2026.07-rc4``.
