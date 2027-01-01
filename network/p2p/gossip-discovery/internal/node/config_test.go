package node

import "testing"

func TestValidateRejectsUnknownDiscovery(t *testing.T) {
	cfg := DefaultConfig()
	cfg.Discovery = "bluetooth"
	if err := Validate(cfg); err == nil {
		t.Fatal("expected error")
	}
}

func TestValidateAcceptsDefaults(t *testing.T) {
	if err := Validate(DefaultConfig()); err != nil {
		t.Fatal(err)
	}
}
