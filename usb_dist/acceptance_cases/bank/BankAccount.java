public class BankAccount {
    private int balance;
    public BankAccount(int openingBalance) {
        if (openingBalance < 0) throw new IllegalArgumentException();
        balance = openingBalance;
    }
    public void deposit(int amount) {
        // TODO: reject amount <= 0, otherwise add amount to balance.
    }
    public int getBalance() { return balance; }
}
