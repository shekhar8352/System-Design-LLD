#pragma once

class Clock {
public:
    virtual ~Clock() = default;
    virtual long now() const = 0;
};

class FakeClock : public Clock {
    long t;
public:
    explicit FakeClock(long start = 0) : t(start) {}
    long now() const override { return t; }
    void set(long time) { t = time; }
};
