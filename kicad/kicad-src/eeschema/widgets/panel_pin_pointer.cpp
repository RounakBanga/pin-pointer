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

#include <widgets/panel_pin_pointer.h>

#include <widgets/ui_common.h>

#include <wx/button.h>
#include <wx/sizer.h>
#include <wx/statline.h>
#include <wx/stattext.h>
#include <wx/tglbtn.h>

wxDEFINE_EVENT( EVT_PIN_POINTER_ENABLE, wxCommandEvent );
wxDEFINE_EVENT( EVT_PIN_POINTER_ACCEPT, wxCommandEvent );
wxDEFINE_EVENT( EVT_PIN_POINTER_PREVIEW, wxCommandEvent );


namespace
{
wxString roleName( const wxString& aRole )
{
    static const std::map<wxString, wxString> names = {
        { wxS( "pullup" ), _( "Pull-up" ) },
        { wxS( "pulldown" ), _( "Pull-down" ) },
        { wxS( "series" ), _( "Series" ) },
        { wxS( "divider_leg" ), _( "Divider" ) },
        { wxS( "bypass_to_gnd" ), _( "Bypass" ) },
        { wxS( "series_ac" ), _( "AC coupling" ) },
        { wxS( "crystal_load" ), _( "Crystal load" ) },
        { wxS( "rail_filter" ), _( "Rail filter" ) },
        { wxS( "esd_protection" ), _( "ESD protection" ) },
        { wxS( "clamp" ), _( "Clamp" ) },
        { wxS( "indicator" ), _( "Indicator" ) },
        { wxS( "clock_source" ), _( "Clock" ) },
        { wxS( "reset_button" ), _( "Reset" ) },
        { wxS( "boot_select" ), _( "Boot select" ) },
        { wxS( "user_button" ), _( "User" ) },
        { wxS( "header_breakout" ), _( "Header" ) },
        { wxS( "peripheral" ), _( "Peripheral" ) },
    };

    auto it = names.find( aRole );
    return it != names.end() ? it->second : aRole;
}


wxString familyName( const wxString& aFamily )
{
    static const std::map<wxString, wxString> names = {
        { wxS( "resistor" ), _( "resistor" ) },    { wxS( "capacitor" ), _( "capacitor" ) },
        { wxS( "inductor" ), _( "inductor" ) },    { wxS( "ferrite" ), _( "ferrite bead" ) },
        { wxS( "diode" ), _( "diode" ) },          { wxS( "led" ), _( "LED" ) },
        { wxS( "tvs_esd" ), _( "TVS diode" ) },    { wxS( "transistor" ), _( "transistor" ) },
        { wxS( "crystal" ), _( "crystal" ) },      { wxS( "switch" ), _( "switch" ) },
        { wxS( "connector" ), _( "connector" ) },  { wxS( "ic" ), _( "IC" ) },
    };

    auto it = names.find( aFamily );
    return it != names.end() ? it->second : aFamily;
}
} // namespace


/**
 * One clickable suggestion: rank, title, evidence line and rule notes. Hover highlights it; a click (or Enter)
 * emits EVT_PIN_POINTER_ACCEPT with the row index.
 */
class PIN_POINTER_SUGGESTION_ROW : public wxPanel
{
public:
    PIN_POINTER_SUGGESTION_ROW( wxWindow* aParent, int aIndex ) :
            wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_SIMPLE | wxTAB_TRAVERSAL ),
            m_index( aIndex )
    {
        wxFont info = KIUI::GetInfoFont( this );
        wxFont bold = GetFont().Bold();

        m_rank = new wxStaticText( this, wxID_ANY, wxString::Format( wxS( "%d" ), aIndex + 1 ) );
        m_rank->SetFont( bold );
        m_title = new wxStaticText( this, wxID_ANY, wxEmptyString );
        m_title->SetFont( bold );
        m_percent = new wxStaticText( this, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                                      wxALIGN_RIGHT );
        m_percent->SetFont( bold );
        m_detail = new wxStaticText( this, wxID_ANY, wxEmptyString );
        m_detail->SetFont( info );
        m_note = new wxStaticText( this, wxID_ANY, wxEmptyString );
        m_note->SetFont( info );
        m_note->SetForegroundColour( wxColour( 0xA6, 0x5E, 0x00 ) );

        wxBoxSizer* top = new wxBoxSizer( wxHORIZONTAL );
        top->Add( m_rank, 0, wxRIGHT | wxALIGN_CENTER_VERTICAL, 8 );
        top->Add( m_title, 1, wxALIGN_CENTER_VERTICAL );
        top->Add( m_percent, 0, wxLEFT | wxALIGN_CENTER_VERTICAL, 8 );

        wxBoxSizer* col = new wxBoxSizer( wxVERTICAL );
        col->Add( top, 0, wxEXPAND );
        col->Add( m_detail, 0, wxEXPAND | wxTOP, 2 );
        col->Add( m_note, 0, wxEXPAND | wxTOP, 2 );

        wxBoxSizer* outer = new wxBoxSizer( wxVERTICAL );
        outer->Add( col, 1, wxEXPAND | wxALL, 6 );
        SetSizer( outer );

        SetCursor( wxCursor( wxCURSOR_HAND ) );
        m_normal = GetBackgroundColour();
        m_hover = wxSystemSettings::GetColour( wxSYS_COLOUR_HIGHLIGHT ).ChangeLightness( 170 );

        bindMouse( this );
        bindMouse( m_rank );
        bindMouse( m_title );
        bindMouse( m_percent );
        bindMouse( m_detail );
        bindMouse( m_note );
    }

    void SetSuggestion( const PP_SUGGESTION& aSuggestion )
    {
        m_title->SetLabel( PANEL_PIN_POINTER::FriendlyTitle( aSuggestion ) );
        m_percent->SetLabel( wxString::Format( wxS( "%.0f%%" ), aSuggestion.cand.pSeen * 100.0 ) );
        m_detail->SetLabel( wxString::Format( _( "Seen in %d of %d designs" ), aSuggestion.cand.nSupport,
                                              aSuggestion.cand.nDenominator ) );

        wxString notes;

        for( const PP_REASON& reason : aSuggestion.reasons )
        {
            if( reason.type == "rule" )
                notes += ( notes.IsEmpty() ? wxS( "" ) : wxS( "\n" ) ) + wxString::FromUTF8( reason.text );
        }

        m_note->SetLabel( notes );
        m_note->Show( !notes.IsEmpty() );
        SetToolTip( wxString::FromUTF8( aSuggestion.cand.label ) );
        Layout();
    }

    void Rewrap( int aWidth )
    {
        m_note->Wrap( aWidth - 24 );
        m_detail->Wrap( aWidth - 24 );
        Layout();
    }

private:
    void bindMouse( wxWindow* aWindow )
    {
        aWindow->Bind( wxEVT_ENTER_WINDOW, [this]( wxMouseEvent& ) { highlight( true ); } );
        aWindow->Bind( wxEVT_LEAVE_WINDOW,
                       [this]( wxMouseEvent& )
                       {
                           // Moving between the row's own children is not leaving the row.
                           wxPoint p = ScreenToClient( wxGetMousePosition() );
                           highlight( GetClientRect().Contains( p ) );
                       } );
        aWindow->Bind( wxEVT_LEFT_UP, [this]( wxMouseEvent& ) { accept(); } );
    }

    void highlight( bool aOn )
    {
        SetBackgroundColour( aOn ? m_hover : m_normal );
        Refresh();

        if( aOn && !m_previewed )
        {
            wxCommandEvent evt( EVT_PIN_POINTER_PREVIEW, GetId() );
            evt.SetEventObject( this );
            evt.SetInt( m_index );
            ProcessWindowEvent( evt );
        }

        m_previewed = aOn;
    }

    void accept()
    {
        wxCommandEvent evt( EVT_PIN_POINTER_ACCEPT, GetId() );
        evt.SetEventObject( this );
        evt.SetInt( m_index );
        ProcessWindowEvent( evt );
    }

    int          m_index;
    bool         m_previewed = false;
    wxStaticText* m_rank;
    wxStaticText* m_title;
    wxStaticText* m_percent;
    wxStaticText* m_detail;
    wxStaticText* m_note;
    wxColour     m_normal;
    wxColour     m_hover;
};


wxString PANEL_PIN_POINTER::FriendlyTitle( const PP_SUGGESTION& aSuggestion )
{
    wxString family = wxString::FromUTF8( aSuggestion.partOrFamily );
    wxString role = roleName( wxString::FromUTF8( aSuggestion.role ) );
    wxString value = wxString::FromUTF8( aSuggestion.valueBucket );
    wxString title;

    if( aSuggestion.partOrFamily == "resistor" || aSuggestion.partOrFamily == "capacitor"
        || aSuggestion.partOrFamily == "inductor" || aSuggestion.partOrFamily == "ferrite"
        || aSuggestion.partOrFamily == "diode" || aSuggestion.partOrFamily == "led"
        || aSuggestion.partOrFamily == "tvs_esd" || aSuggestion.partOrFamily == "transistor"
        || aSuggestion.partOrFamily == "crystal" || aSuggestion.partOrFamily == "switch"
        || aSuggestion.partOrFamily == "connector" || aSuggestion.partOrFamily == "ic" )
    {
        title = role + wxS( " " ) + familyName( family );
    }
    else if( aSuggestion.partOrFamily.empty() || aSuggestion.partOrFamily == "~" )
    {
        // Many schematics leave generic parts unnamed: say so instead of showing a bare tilde.
        title = _( "Unnamed part" ) + wxS( " (" ) + role.Lower() + wxS( ")" );
    }
    else
    {
        title = family + wxS( " (" ) + role.Lower() + wxS( ")" );   // a specific IC / module part key
    }

    if( !value.IsEmpty() && value != wxS( "unknown" ) )
        title += wxS( ", " ) + value;

    return title;
}


PANEL_PIN_POINTER::PANEL_PIN_POINTER( wxWindow* aParent ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxTAB_TRAVERSAL )
{
    wxFont info = KIUI::GetInfoFont( this );
    wxFont bold = GetFont().Bold();

    wxStaticText* title = new wxStaticText( this, wxID_ANY, _( "Pin-Pointer" ) );
    title->SetFont( bold );

    m_toggle = new wxToggleButton( this, wxID_ANY, _( "Off" ) );
    m_toggle->SetToolTip( _( "Turn Pin-Pointer suggestions on or off" ) );

    wxBoxSizer* header = new wxBoxSizer( wxHORIZONTAL );
    header->Add( title, 1, wxALIGN_CENTER_VERTICAL );
    header->Add( m_toggle, 0, wxALIGN_CENTER_VERTICAL );

    m_pinLabel = new wxStaticText( this, wxID_ANY, wxEmptyString );
    m_pinLabel->SetFont( bold );
    m_functionsLabel = new wxStaticText( this, wxID_ANY, wxEmptyString );
    m_functionsLabel->SetFont( info );
    m_functionsLabel->SetForegroundColour( wxSystemSettings::GetColour( wxSYS_COLOUR_GRAYTEXT ) );

    m_messageLabel = new wxStaticText( this, wxID_ANY, wxEmptyString );
    m_messageLabel->SetFont( info );

    m_rowsSizer = new wxBoxSizer( wxVERTICAL );

    for( int i = 0; i < 3; ++i )
    {
        PIN_POINTER_SUGGESTION_ROW* row = new PIN_POINTER_SUGGESTION_ROW( this, i );
        row->Hide();
        m_rows.push_back( row );
        m_rowsSizer->Add( row, 0, wxEXPAND | wxBOTTOM, 4 );
    }

    m_flagsTitle = new wxStaticText( this, wxID_ANY, _( "Warnings" ) );
    m_flagsTitle->SetFont( bold );
    m_flagsTitle->Hide();
    m_flagsText = new wxStaticText( this, wxID_ANY, wxEmptyString );
    m_flagsText->SetFont( info );
    m_flagsText->SetForegroundColour( wxColour( 0x84, 0x1F, 0x27 ) );
    m_flagsText->Hide();

    m_statusLabel = new wxStaticText( this, wxID_ANY, wxEmptyString );
    m_statusLabel->SetFont( info );
    m_statusLabel->SetForegroundColour( wxSystemSettings::GetColour( wxSYS_COLOUR_GRAYTEXT ) );

    wxBoxSizer* main = new wxBoxSizer( wxVERTICAL );
    main->Add( header, 0, wxEXPAND | wxALL, 6 );
    main->Add( new wxStaticLine( this ), 0, wxEXPAND | wxLEFT | wxRIGHT, 6 );
    main->Add( m_pinLabel, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, 8 );
    main->Add( m_functionsLabel, 0, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, 8 );
    main->Add( m_messageLabel, 0, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, 8 );
    main->Add( m_rowsSizer, 0, wxEXPAND | wxLEFT | wxRIGHT, 6 );
    main->Add( m_flagsTitle, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, 8 );
    main->Add( m_flagsText, 0, wxEXPAND | wxLEFT | wxRIGHT, 8 );
    main->AddStretchSpacer( 1 );
    main->Add( m_statusLabel, 0, wxEXPAND | wxALL, 8 );
    SetSizer( main );

    m_toggle->Bind( wxEVT_TOGGLEBUTTON, &PANEL_PIN_POINTER::onToggle, this );
    Bind( wxEVT_SIZE, &PANEL_PIN_POINTER::onSize, this );

    SetSuggestionsEnabled( false );
    ShowIdle( _( "Turn Pin-Pointer on, then hover a chip pin." ) );
}


int PANEL_PIN_POINTER::GetMinDockWidth() const
{
    return FromDIP( 260 );
}


void PANEL_PIN_POINTER::SetSuggestionsEnabled( bool aEnabled )
{
    m_toggle->SetValue( aEnabled );
    m_toggle->SetLabel( aEnabled ? _( "On" ) : _( "Off" ) );
}


bool PANEL_PIN_POINTER::IsSuggestionsEnabled() const
{
    return m_toggle->GetValue();
}


void PANEL_PIN_POINTER::SetStatus( const wxString& aText )
{
    m_statusLabel->SetLabel( aText );
    rewrap();
}


void PANEL_PIN_POINTER::ShowIdle( const wxString& aMessage )
{
    m_pinLabel->SetLabel( wxEmptyString );
    m_functionsLabel->SetLabel( wxEmptyString );
    m_messageLabel->SetLabel( aMessage );
    m_messageLabel->Show( !aMessage.IsEmpty() );

    for( PIN_POINTER_SUGGESTION_ROW* row : m_rows )
        row->Hide();

    m_flagsTitle->Hide();
    m_flagsText->Hide();
    rewrap();
}


wxString PANEL_PIN_POINTER::GetPinTitle() const
{
    return m_pinLabel->GetLabel();
}


wxString PANEL_PIN_POINTER::GetPinDetail() const
{
    return m_functionsLabel->GetLabel();
}


void PANEL_PIN_POINTER::ShowHoveredPin( const wxString& aTitle, const wxString& aDetail, const wxString& aMessage )
{
    ShowIdle( aMessage );
    m_pinLabel->SetLabel( aTitle );
    m_functionsLabel->SetLabel( aDetail );
    rewrap();
}


void PANEL_PIN_POINTER::ShowResult( const PP_RESULT& aResult )
{
    m_pinLabel->SetLabel( wxString::FromUTF8( aResult.chipRef + " \xC2\xB7 " + aResult.pin ) );

    wxString functions;

    for( const std::string& fn : aResult.functions )
        functions += ( functions.IsEmpty() ? wxS( "" ) : wxS( ", " ) ) + wxString::FromUTF8( fn );

    m_functionsLabel->SetLabel( functions );

    if( aResult.abstain )
        m_messageLabel->SetLabel( _( "Not enough examples for this pin to suggest anything." ) );
    else
        m_messageLabel->SetLabel( wxEmptyString );

    m_messageLabel->Show( aResult.abstain );

    for( size_t i = 0; i < m_rows.size(); ++i )
    {
        if( i < aResult.top3.size() )
        {
            m_rows[i]->SetSuggestion( aResult.top3[i] );
            m_rows[i]->Show();
        }
        else
        {
            m_rows[i]->Hide();
        }
    }

    wxString flags;

    for( const PP_FLAG& flag : aResult.flags )
    {
        if( flag.pin == aResult.pin || flag.severity == "warning" )
            flags += ( flags.IsEmpty() ? wxS( "" ) : wxS( "\n" ) ) + wxString::FromUTF8( flag.pin + ": " + flag.description );
    }

    m_flagsText->SetLabel( flags );
    m_flagsTitle->Show( !flags.IsEmpty() );
    m_flagsText->Show( !flags.IsEmpty() );
    rewrap();
}


void PANEL_PIN_POINTER::onToggle( wxCommandEvent& aEvent )
{
    bool on = m_toggle->GetValue();
    m_toggle->SetLabel( on ? _( "On" ) : _( "Off" ) );

    wxCommandEvent evt( EVT_PIN_POINTER_ENABLE, GetId() );
    evt.SetEventObject( this );
    evt.SetInt( on ? 1 : 0 );
    ProcessWindowEvent( evt );
}


void PANEL_PIN_POINTER::onSize( wxSizeEvent& aEvent )
{
    rewrap();
    aEvent.Skip();
}


void PANEL_PIN_POINTER::rewrap()
{
    int width = GetClientSize().x - FromDIP( 20 );

    if( width > 40 )
    {
        m_messageLabel->Wrap( width );
        m_flagsText->Wrap( width );
        m_statusLabel->Wrap( width );

        for( PIN_POINTER_SUGGESTION_ROW* row : m_rows )
            row->Rewrap( width );
    }

    Layout();
}
