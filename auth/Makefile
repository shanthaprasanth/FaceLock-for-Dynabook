CC ?= gcc
CFLAGS := -std=c11 -Wall -Wextra -Werror -pedantic -O2 -D_FORTIFY_SOURCE=2 -fstack-protector-strong
LDFLAGS := -Wl,-z,relro,-z,now

all: test_protocol facelock-authd pam_facelock.so test_pam_harness

facelock_protocol.o: facelock_protocol.c facelock_protocol.h
	$(CC) $(CFLAGS) -fPIC -c facelock_protocol.c -o $@

test_protocol: test_protocol.c facelock_protocol.o facelock_protocol.h
	$(CC) $(CFLAGS) test_protocol.c facelock_protocol.o -o $@ $(LDFLAGS)

facelock-authd: facelock-authd.c facelock_protocol.o facelock_protocol.h
	$(CC) $(CFLAGS) -fPIE -pie facelock-authd.c facelock_protocol.o -o $@ $(LDFLAGS)

pam_facelock.so: pam_facelock.c facelock_protocol.o facelock_protocol.h
	$(CC) $(CFLAGS) -fPIC -shared pam_facelock.c facelock_protocol.o -o $@ -lpam $(LDFLAGS)

test_pam_harness: test_pam_harness.c pam_facelock.c facelock_protocol.o facelock_protocol.h
	$(CC) $(CFLAGS) test_pam_harness.c pam_facelock.c facelock_protocol.o -o $@ $(LDFLAGS)

test: test_protocol
	./test_protocol

clean:
	rm -f facelock_protocol.o test_protocol facelock-authd pam_facelock.so test_pam_harness

.PHONY: all test clean
