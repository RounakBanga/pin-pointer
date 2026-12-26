/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation; either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

#ifndef PANEL_PIN_POINTER_H
#define PANEL_PIN_POINTER_H

#include <pin_pointer/engine/pp_types.h>

#include <wx/panel.h>
#include <wx/string.h>

#include <vector>

class wxStaticText;
class wxCheckBox;
class wxBoxSizer;
class PIN_POINTER_ACTION;
class PIN_POINTER_SUGGESTION_ROW;

/// AUI pane name of the Pin-Pointer panel.
inline wxString PinPointerPaneName() { return wxS( "PinPointer" ); }

/// Sent to the parent frame when the on/off switch changes; GetInt() is the new state (1 = on).
wxDECLARE_EVENT( EVT_PIN_POINTER_ENABLE, wxCommandEvent );

/// Sent to the parent frame when the user picks a suggestion; GetInt() is its 0-based index.
wxDECLARE_EVENT( EVT_PIN_POINTER_ACCEPT, wxCommandEvent );

/// Sent when the user asks for every essential part of the hovered chip.
wxDECLARE_EVENT( EVT_PIN_POINTER_ESSENTIALS, wxCommandEvent );

/// Sent while the pointer rests on a suggestion row; GetInt() is its 0-based index (shows its ghost on the canvas).
wxDECLARE_EVENT( EVT_PIN_POINTER_PREVIEW, wxCommandEvent );

/**
 * Dockable Pin-Pointer panel: the master on/off switch, the hovered pin, the three ranked suggestions with
 * the evidence behind them, and any omission warnings for the chip.
 *
 * The panel only displays; the controller owns all state and talks to it through wx events.
 */
class PANEL_PIN_POINTER : public wxPanel
{
public:
    PANEL_PIN_POINTER( wxWindow* aParent );

    /// Minimum width the layout needs when docked.
    int GetMinDockWidth() const;

    /// Set the on/off switch without emitting EVT_PIN_POINTER_ENABLE.
    void SetSuggestionsEnabled( bool aEnabled );
    bool IsSuggestionsEnabled() const;

    /// One-line status at the bottom (model state, latency, errors).
    void SetStatus( const wxString& aText );

    /// Nothing to suggest: clears the pin header and rows and shows @a aMessage.
    void ShowIdle( const wxString& aMessage );

    /// Show the identity of the hovered pin ("U1 · 14", "GPIO0 (bidirectional)") with no suggestions.
    void ShowHoveredPin( const wxString& aTitle, const wxString& aDetail, const wxString& aMessage = wxEmptyString );

    /// Text of the pin header currently shown (used to keep it while a message changes).
    wxString GetPinTitle() const;
    wxString GetPinDetail() const;

    /// Offer the chip's missing essential parts as one button; zero hides it.
    void SetEssentials( int aCount, const wxString& aDetails );

    /// Where the essentials button is on the screen (for the end-to-end checks, which click it).
    wxPoint GetEssentialsCentre() const;

    /// Show suggestions and warnings for one hovered anchor-chip pin.
    void ShowResult( const PP_RESULT& aResult );

    /// "Pull-up resistor" / "Bypass capacitor" style title for a label such as resistor:pullup:4.7k-10k.
    static wxString FriendlyTitle( const PP_SUGGESTION& aSuggestion );

private:
    void onToggle( wxCommandEvent& aEvent );
    void onSize( wxSizeEvent& aEvent );
    void rewrap();

    wxCheckBox*                              m_toggle;
    wxStaticText*                            m_pinLabel;
    wxStaticText*                            m_functionsLabel;
    wxStaticText*                            m_messageLabel;
    wxStaticText*                            m_flagsTitle;
    wxStaticText*                            m_flagsText;
    wxStaticText*                            m_statusLabel;
    wxStaticText*                            m_orderNote;
    PIN_POINTER_ACTION*                                m_essentials;

    // Unwrapped copies of the wrapped labels.
    wxString                                 m_messageText;
    wxString                                 m_orderText;
    wxString                                 m_flagsRaw;
    wxString                                 m_statusText;
    int                                      m_wrapWidth = -1;
    wxBoxSizer*                              m_rowsSizer;
    std::vector<PIN_POINTER_SUGGESTION_ROW*> m_rows;
};

#endif // PANEL_PIN_POINTER_H
