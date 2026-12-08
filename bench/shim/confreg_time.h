#ifndef CONFREG_TIME_H
#define CONFREG_TIME_H

extern unsigned long CONFREG_TIMER_BASE;
extern unsigned long CONFREG_CLOCKS_PER_SEC;
extern unsigned long CORE_CLOCKS_PER_SEC;

#define MSEC_PER_SEC 1000L
#define USEC_PER_MSEC 1000L
#define NSEC_PER_USEC 1000L
#define NSEC_PER_MSCEC 1000000L
#define USEC_PER_SEC 1000000L
#define NSEC_PER_SEC 1000000000L
#define FSEC_PER_SEC 1000000000000000LL

unsigned long get_cpu_clock_count(void);
unsigned long get_confreg_clock_count(void);
unsigned long get_clock_count(void);
unsigned long get_ns(void);
unsigned long get_us(void);

#endif
