/* SPDX-License-Identifier: MIT
 * The bionic-compatible math functions in libm/, built with a bnc_ prefix. */
#ifndef CAPSTAN_BNC_MATH_H
#define CAPSTAN_BNC_MATH_H
float bnc_powf(float, float);
float bnc_expf(float);
float bnc_exp2f(float);
float bnc_log10f(float);
double bnc_log10(double);
double bnc_cos(double);
double bnc_sin(double);
void bnc_sincos(double, double *, double *);
#endif
