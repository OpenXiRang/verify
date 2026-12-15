#![no_std]
#![no_main]

use core::arch::global_asm;
use core::cell::RefCell;
use core::fmt::Write;
use core::panic::PanicInfo;
use core::ptr::{read_volatile, write_volatile};

use critical_section::Mutex;
use embassy_executor::Spawner;
use embassy_sync::blocking_mutex::raw::CriticalSectionRawMutex;
use embassy_sync::channel::Channel;
use embassy_time::{Duration, Timer};
use embassy_time_driver::{Driver, time_driver_impl};
use embassy_time_queue_utils::Queue;

global_asm!(
    r#"
    .section .text.init
    .globl _start
_start:
    la sp, _stack_top
    la t0, __bss_start
    la t1, __bss_end
1:
    bge t0, t1, 2f
    sw zero, 0(t0)
    addi t0, t0, 4
    j 1b
2:
    call rust_main
3:
    wfi
    j 3b
"#
);

struct ClintCriticalSection;
critical_section::set_impl!(ClintCriticalSection);

unsafe impl critical_section::Impl for ClintCriticalSection {
    unsafe fn acquire() -> bool {
        let mstatus: usize;
        core::arch::asm!("csrrci {}, mstatus, 8", out(reg) mstatus, options(nomem, nostack));
        (mstatus & 8) != 0
    }

    unsafe fn release(was_enabled: bool) {
        if was_enabled {
            core::arch::asm!("csrsi mstatus, 8", options(nomem, nostack));
        }
    }
}

struct ClintDriver {
    queue: Mutex<RefCell<Queue>>,
}

time_driver_impl!(static DRIVER: ClintDriver = ClintDriver {
    queue: Mutex::new(RefCell::new(Queue::new())),
});

impl Driver for ClintDriver {
    fn now(&self) -> u64 {
        const MTIME_LO: *const u32 = 0x0200_BFF8 as *const u32;
        const MTIME_HI: *const u32 = 0x0200_BFFC as *const u32;
        unsafe {
            loop {
                let hi1 = read_volatile(MTIME_HI);
                let lo = read_volatile(MTIME_LO);
                let hi2 = read_volatile(MTIME_HI);
                if hi1 == hi2 {
                    return ((hi1 as u64) << 32) | (lo as u64);
                }
            }
        }
    }

    fn schedule_wake(&self, at: u64, waker: &core::task::Waker) {
        critical_section::with(|cs| {
            let mut q = self.queue.borrow(cs).borrow_mut();
            if q.schedule_wake(at, waker) {
                // Polling spin executor re-checks queue; no WFI sleep used.
            }
        });
    }
}

struct Uart;
impl Uart {
    fn putc(b: u8) {
        const UART_THR: *mut u8 = 0x1000_0000 as *mut u8;
        const UART_LSR: *const u8 = 0x1000_0005 as *const u8;
        unsafe {
            while (read_volatile(UART_LSR) & 0x20) == 0 {}
            write_volatile(UART_THR, b);
        }
    }
}

impl Write for Uart {
    fn write_str(&mut self, s: &str) -> core::fmt::Result {
        for b in s.bytes() {
            if b == b'\n' {
                Uart::putc(b'\r');
            }
            Uart::putc(b);
        }
        Ok(())
    }
}

macro_rules! uprintln {
    ($($arg:tt)*) => {{
        let _ = writeln!(Uart, $($arg)*);
    }};
}

fn qemu_exit(code: u32) -> ! {
    const SIFIVE_TEST: *mut u32 = 0x0010_0000 as *mut u32;
    unsafe {
        write_volatile(SIFIVE_TEST, code);
    }
    loop {}
}

static CH: Channel<CriticalSectionRawMutex, u32, 4> = Channel::new();

#[embassy_executor::task]
async fn producer() {
    for i in 1..=5u32 {
        Timer::after(Duration::from_millis(2)).await;
        CH.send(i * 10).await;
    }
}

#[embassy_executor::task]
async fn consumer() {
    let mut sum = 0u32;
    for _ in 0..5 {
        sum += CH.receive().await;
    }
    uprintln!("EMBASSY_ASYNC_RTOS_PASS sum={}", sum);
    if sum == 150 {
        qemu_exit(0x5555);
    } else {
        qemu_exit(0x3333);
    }
}

#[embassy_executor::task]
async fn tick_pump() {
    loop {
        critical_section::with(|cs| {
            let now = DRIVER.now();
            let _ = DRIVER.queue.borrow(cs).borrow_mut().next_expiration(now);
        });
        embassy_futures::yield_now().await;
    }
}

#[no_mangle]
pub extern "C" fn rust_main() -> ! {
    uprintln!("EMBASSY_BOOT_START");
    static mut EXECUTOR: Option<embassy_executor::Executor> = None;
    let exec = unsafe {
        EXECUTOR = Some(embassy_executor::Executor::new());
        EXECUTOR.as_mut().unwrap()
    };
    exec.run(|spawner: Spawner| {
        spawner.must_spawn(tick_pump());
        spawner.must_spawn(producer());
        spawner.must_spawn(consumer());
    });
}

#[panic_handler]
fn panic(info: &PanicInfo) -> ! {
    uprintln!("EMBASSY_PANIC: {}", info);
    qemu_exit(0x3333);
}
