// Package alert delivers JOB-FAIL-001 notifications when a job's attempts run
// out. Alerts carry identifiers only: no secrets, no row data.
package alert

import (
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/smtp"
	"strconv"
	"strings"
	"time"

	"__APP__/internal/config"
	"__APP__/internal/runlog"
)

// Alert describes an exhausted job.
type Alert struct {
	JobKey        string
	Attempts      int
	LastCode      runlog.Code
	LastServiceID string
}

// Alerter delivers an Alert.
type Alerter interface {
	Send(ctx context.Context, a Alert) error
}

type logAlerter struct{ l *slog.Logger }

// NewLog returns an Alerter that writes one ERROR record, message JOB-FAIL-001.
func NewLog(l *slog.Logger) Alerter { return logAlerter{l} }

func (a logAlerter) Send(ctx context.Context, al Alert) error {
	a.l.LogAttrs(ctx, slog.LevelError, string(runlog.CodeFail),
		slog.String("job", al.JobKey),
		slog.Int("attempts", al.Attempts),
		slog.String("last_code", string(al.LastCode)),
		slog.String("last_service_id", al.LastServiceID),
	)
	return nil
}

type smtpAlerter struct{ cfg config.SMTP }

// NewSMTP returns an Alerter that mails via an unauthenticated internal relay.
func NewSMTP(cfg config.SMTP) Alerter { return smtpAlerter{cfg} }

const smtpTimeout = 30 * time.Second

// Send delivers the alert, bounded by smtpTimeout or ctx's deadline. It uses
// STARTTLS when the relay offers it.
func (s smtpAlerter) Send(ctx context.Context, al Alert) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := s.send(ctx, composeMessage(s.cfg, al)); err != nil {
		return fmt.Errorf("smtp alert: %w", err)
	}
	return nil
}

func (s smtpAlerter) send(ctx context.Context, msg []byte) error {
	addr := net.JoinHostPort(s.cfg.Host, strconv.Itoa(s.cfg.Port))
	d := net.Dialer{Timeout: smtpTimeout}
	conn, err := d.DialContext(ctx, "tcp", addr)
	if err != nil {
		return err
	}
	defer conn.Close()
	deadline := time.Now().Add(smtpTimeout)
	if dl, ok := ctx.Deadline(); ok && dl.Before(deadline) {
		deadline = dl
	}
	if err := conn.SetDeadline(deadline); err != nil {
		return err
	}
	stop := context.AfterFunc(ctx, func() { conn.Close() })
	defer stop()

	c, err := smtp.NewClient(conn, s.cfg.Host)
	if err != nil {
		return err
	}
	defer c.Close()
	if ok, _ := c.Extension("STARTTLS"); ok {
		if err := c.StartTLS(&tls.Config{ServerName: s.cfg.Host}); err != nil {
			return err
		}
	}
	if err := c.Mail(s.cfg.From); err != nil {
		return err
	}
	for _, to := range s.cfg.To {
		if err := c.Rcpt(to); err != nil {
			return err
		}
	}
	w, err := c.Data()
	if err != nil {
		return err
	}
	if _, err := w.Write(msg); err != nil {
		return err
	}
	if err := w.Close(); err != nil {
		return err
	}
	return c.Quit()
}

var headerSafe = strings.NewReplacer("\r", "", "\n", "")

func composeMessage(cfg config.SMTP, a Alert) []byte {
	var b strings.Builder
	b.WriteString("From: " + headerSafe.Replace(cfg.From) + "\r\n")
	b.WriteString("To: " + headerSafe.Replace(strings.Join(cfg.To, ", ")) + "\r\n")
	b.WriteString("Subject: [__APP__] " + string(runlog.CodeFail) + " " + headerSafe.Replace(a.JobKey) + "\r\n")
	b.WriteString("Content-Type: text/plain; charset=utf-8\r\n\r\n")
	fmt.Fprintf(&b, "Job: %s\r\nAttempts: %d\r\nLast code: %s\r\nLast service id: %s\r\n",
		a.JobKey, a.Attempts, a.LastCode, a.LastServiceID)
	return []byte(b.String())
}

type multi []Alerter

// Multi sends to every alerter even when one fails, returning joined errors.
func Multi(as ...Alerter) Alerter { return multi(as) }

func (m multi) Send(ctx context.Context, a Alert) error {
	var errs []error
	for _, x := range m {
		if err := x.Send(ctx, a); err != nil {
			errs = append(errs, err)
		}
	}
	return errors.Join(errs...)
}
