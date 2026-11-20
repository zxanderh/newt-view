/* Android's provider loader prepares this library through its RELRO path.
 * Gecko loads its own unchanged native libraries after the Java factory starts.
 * This freestanding x86_64 shim deliberately has no host libc dependencies.
 */
__attribute__((visibility("default")))
int JNI_OnLoad(void *vm, void *reserved) {
    (void) vm;
    (void) reserved;
    return 0x00010006; /* JNI_VERSION_1_6 */
}
