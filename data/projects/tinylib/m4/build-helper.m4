dnl build-helper.m4 - small macros used by configure.ac
dnl
AC_DEFUN([TL_CHECK_WARNINGS],
[
  AC_MSG_CHECKING([for preferred warning flags])
  TL_WARN_CFLAGS="-Wall -Wextra"
  AC_SUBST([TL_WARN_CFLAGS])
  AC_MSG_RESULT([$TL_WARN_CFLAGS])
])

AC_DEFUN([TL_SET_PREFIX_DEFAULTS],
[
  AC_MSG_CHECKING([for default install prefix])
  test "x$prefix" = xNONE && prefix=/usr/local
  AC_MSG_RESULT([$prefix])
])
